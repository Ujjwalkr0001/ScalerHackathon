import tempfile
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import server
import assistant


class ShopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir_patch = patch.object(server, "DATA_DIR", Path(self.temp.name))
        self.db_patch = patch.object(server, "DB_PATH", Path(self.temp.name) / "test.db")
        self.dir_patch.start(); self.db_patch.start()
        self.addCleanup(self.dir_patch.stop); self.addCleanup(self.db_patch.stop)
        server.init_db()
        with server.connect() as db:
            db.executemany("INSERT INTO items(name,unit,price_paise,stock,low_at) VALUES(?,?,?,?,?)", [
                ("Sugar", "kg", 4600, 18, 5), ("Rice", "kg", 6200, 25, 6),
                ("Milk", "packet", 3000, 12, 5), ("Tea", "packet", 12000, 9, 3),
                ("Cooking oil", "litre", 15500, 4, 5), ("Salt", "kg", 2200, 16, 4),
            ])

    def test_empty_inventory_is_not_reseeded_on_restart(self):
        with server.connect() as db:
            db.execute("DELETE FROM items")
        server.init_db()
        with server.connect() as db:
            self.assertEqual(server.state(db)['items'], [])
            self.assertEqual(server.state(db)['partners'], [])

    def action(self, kind, values):
        with server.connect() as db:
            return server.act(db, kind, values)

    def test_sale_invoice_stock_and_credit_payment(self):
        result = self.action("sale", {"customer": "Ramesh", "payment": "credit", "due_date": "2026-12-07", "items": [
            {"name": "Sugar", "quantity": 2}, {"name": "Milk", "quantity": 1}]})
        self.assertEqual(result["invoice_id"], 1)
        with server.connect() as db:
            snapshot = server.state(db)
            self.assertEqual(next(i for i in snapshot["items"] if i["name"] == "Sugar")["stock"], 16)
            self.assertEqual(snapshot["balances"][0]["balance_paise"], 12200)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM invoice_lines").fetchone()[0], 2)
        self.action("payment", {"customer": "Ramesh", "amount": 50})
        with server.connect() as db:
            self.assertEqual(server.state(db)["balances"][0]["balance_paise"], 7200)

    def test_reject_overselling_without_partial_change(self):
        with self.assertRaises(server.AppError):
            self.action("sale", {"customer": "Asha", "items": [{"name": "Rice", "quantity": 30}], "payment": "paid"})
        with server.connect() as db:
            self.assertEqual(server.item_for(db, "Rice")["stock"], 25)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM invoices").fetchone()[0], 0)

    def test_price_item_restock_and_command(self):
        kind, values = server.parse_command("Set sugar price to 52")
        self.action(kind, values)
        self.action("item", {"name": "Biscuits", "unit": "packet", "price": 10, "stock": 20})
        self.action("restock", {"name": "Biscuits", "quantity": 5})
        with server.connect() as db:
            self.assertEqual(server.item_for(db, "Sugar")["price_paise"], 5200)
            self.assertEqual(server.item_for(db, "Biscuits")["stock"], 25)

    def test_multi_item_voice_command_and_optional_ai_fallback(self):
        kind, values = server.parse_command("Sell 2 kg sugar and 1 packet milk to Ramesh on credit")
        self.assertEqual(kind, "sale")
        self.assertEqual(len(values["items"]), 2)
        self.assertEqual(values["customer"], "Ramesh")
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"kind": "price", "payload": {"name": "Sugar", "price": 55}})}}]}
        with patch.dict("server.os.environ", {"OPENAI_API_KEY": "test-only"}), patch.object(server.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
            self.assertEqual(server.interpret_command("चीनी का दाम 55 करो")[0], "price")

    def test_reminder_quote_and_summary(self):
        self.action("reminder", {"text": "Call Ramesh", "due_at": "2026-12-01"})
        self.action("partner", {"seller": "Nearby Shop", "item": "Sugar", "price": 43, "stock": 10, "phone": "9876543210"})
        with server.connect() as db:
            snapshot = server.state(db)
            self.assertEqual(len(snapshot["reminders"]), 1)
            quote = next(p for p in snapshot["partners"] if p["seller"] == "Nearby Shop")
            self.assertEqual(quote["price_paise"], 4300)
            self.assertEqual(server.summary(db, "2026-12")["invoice_count"], 0)

    def chat(self, text, request_id=None, session_id='test-session'):
        return assistant.respond({'text': text, 'session_id': session_id,
                                  **({'request_id': request_id} if request_id else {})}, server)

    def test_amount_sale_asks_quantity_then_records_actual_total(self):
        first = self.chat('I sold sugar for 200')
        self.assertTrue(first['awaiting_reply'])
        self.assertIn('How many kg', first['message'])
        with server.connect() as db:
            self.assertEqual(server.item_for(db, 'Sugar')['stock'], 18)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM invoices').fetchone()[0], 0)
        final = self.chat('2 kg', 'same-request')
        self.assertFalse(final['awaiting_reply'])
        self.assertIn('200.00', final['message'])
        self.assertEqual(self.chat('2 kg', 'same-request')['invoice_id'], final['invoice_id'])
        with server.connect() as db:
            self.assertEqual(server.item_for(db, 'Sugar')['stock'], 16)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM invoices').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT total_paise FROM invoices').fetchone()[0], 20000)
            self.assertEqual(server.item_for(db, 'Sugar')['price_paise'], 4600)

    def test_credit_followups_do_not_lose_amount_or_customer(self):
        self.chat('I sold sugar for 200 on credit')
        middle = self.chat('2 kg')
        self.assertIn('customer', middle['message'])
        final = self.chat('Ramesh')
        self.assertFalse(final['awaiting_reply'])
        with server.connect() as db:
            self.assertEqual(server.state(db)['balances'][0]['balance_paise'], 20000)
        result = self.chat('Ramesh paid 75')
        self.assertIn('125.00', result['message'])

    def test_cancel_and_sessions_keep_drafts_isolated(self):
        self.chat('I sold sugar for 200')
        self.chat('Hello', session_id='other-session')
        result = self.chat('cancel')
        self.assertFalse(result['awaiting_reply'])
        with server.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM invoices').fetchone()[0], 0)

    def test_ai_questions_use_live_snapshot_and_dont_mutate(self):
        with patch.object(assistant.services, 'openai_chat', return_value={'kind': 'chat', 'message': 'You have 18 kg of sugar.'}) as model:
            self.chat('How much sugar is left?')
            self.assertIn('Sugar', model.call_args[0][0][0]['content'])
        with server.connect() as db:
            self.assertEqual(server.item_for(db, 'Sugar')['stock'], 18)

    def test_key_free_sale_and_openai_structured_request(self):
        with patch.dict('services.os.environ', {'OPENAI_API_KEY': '', 'GNANI_STT_KEY': '', 'GNANI_TTS_KEY': ''}), patch.object(assistant.services, 'openai_chat') as model:
            self.chat('I sold sugar for 200')
            self.chat('2 kg, paid in cash')
            model.assert_not_called()
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'kind': 'chat', 'message': 'Hello'})}}]}
        with patch.dict('services.os.environ', {'OPENAI_API_KEY': 'test-only'}), patch.object(assistant.services, 'request', return_value=json.dumps(response).encode()) as provider:
            result = assistant.services.openai_chat([{'role': 'user', 'content': 'Hello'}], schema=assistant.INTENT_SCHEMA)
            self.assertEqual(result['message'], 'Hello')
            self.assertEqual(provider.call_args[0][0], 'https://api.openai.com/v1/chat/completions')
            sent = json.loads(provider.call_args[0][1])
            self.assertEqual(sent['model'], 'gpt-4.1-mini')
            self.assertTrue(sent['response_format']['json_schema']['strict'])

    def test_hindi_sale_followup_keeps_language_and_exact_amount(self):
        first = assistant.respond({'text': 'I sold sugar for 104', 'language': 'hi-IN', 'session_id': 'hindi'}, server)
        self.assertIn('कितने किलो', first['message'])
        final = assistant.respond({'text': '2 kg', 'language': 'auto', 'session_id': 'hindi'}, server)
        self.assertEqual(final['language'], 'hi-IN')
        self.assertTrue(final['message'].startswith('ठीक है'))
        self.assertIn('₹104.00', final['message'])
        self.assertIn('एक सौ चार रुपये', final['speech_text'])
        self.assertIn('बिल नंबर एक', final['speech_text'])
        with server.connect() as db:
            self.assertEqual(server.item_for(db, 'Sugar')['stock'], 16)


if __name__ == "__main__":
    unittest.main()
