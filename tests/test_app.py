import tempfile
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import server


class ShopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir_patch = patch.object(server, "DATA_DIR", Path(self.temp.name))
        self.db_patch = patch.object(server, "DB_PATH", Path(self.temp.name) / "test.db")
        self.dir_patch.start(); self.db_patch.start()
        self.addCleanup(self.dir_patch.stop); self.addCleanup(self.db_patch.stop)
        server.init_db()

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
        response = {"choices": [{"message": {"content": json.dumps({"kind": "price", "payload": {"name": "Sugar", "price": 55}})}}]}
        with patch.dict("server.os.environ", {"GROQ_API_KEY": "test-only"}), patch.object(server.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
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


if __name__ == "__main__":
    unittest.main()
