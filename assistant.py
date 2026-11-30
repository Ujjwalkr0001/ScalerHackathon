"""Conversation state and validated ledger operations, shared by voice and text."""
import json
import re
import threading
import uuid
import services
from speech import reply_language, speech_text
from localization import hindi_reply

CHAT_LOCK = threading.Lock()
PAGES = {'inventory', 'credit', 'nearby', 'reminders', 'reports', 'home'}
ACTIONS = {'sale', 'item', 'price', 'restock', 'payment', 'reminder', 'partner', 'reminder_done'}


def object_schema(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


PAYLOAD_FIELDS = {name: {'type': ['string', 'null']} for name in
                  ['name', 'unit', 'customer', 'payment', 'due_date', 'text', 'due_at', 'seller', 'item', 'phone', 'month']}
PAYLOAD_FIELDS.update({name: {'type': ['number', 'null']} for name in ['price', 'stock', 'quantity', 'amount', 'id']})
PAYLOAD_FIELDS['items'] = {'type': ['array', 'null'], 'items': object_schema({
    'name': {'type': 'string'}, 'quantity': {'type': ['number', 'null']}, 'total': {'type': ['number', 'null']}})}
INTENT_SCHEMA = object_schema({**PAYLOAD_FIELDS,
                               'kind': {'type': 'string', 'enum': sorted(ACTIONS | {'chat', 'navigate', 'find', 'summary', 'cancel', 'stock', 'balance'})},
                               'message': {'type': ['string', 'null']},
                               'page': {'type': ['string', 'null'], 'enum': sorted(PAGES) + [None]}})


def built_in(text, pending, shop):
    t = re.sub(r'\s+', ' ', text.lower().strip(' .!?'))
    t = re.sub(r'^(?:i |we |please )', '', t)
    if t in {'cancel', 'cancel that', 'never mind', 'nevermind', 'start over'}:
        return {'kind': 'cancel'}
    if pending:
        values = pending['payload']
        kind = pending['kind']
        missing = pending.get('missing')
        patch = {}
        number = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:kg|kilo|kilos|kilograms|packets?|litres?|pieces?)?(?:[, ]+(?:it was )?(?:paid(?: in)? )?(?:cash|credit|on credit))?', t)
        if number and missing in {'quantity', 'price', 'stock', 'amount'}:
            if missing == 'quantity' and kind == 'sale':
                values['items'][pending.get('item_index', 0)]['quantity'] = number[1]
                if re.search(r'\bcredit\b', t): patch['payment'] = 'credit'
                if re.search(r'\bcash\b', t): patch['payment'] = 'paid'
            else:
                patch[missing] = number[1]
        elif missing == 'customer' and re.fullmatch(r'(?:for |to |customer is )?([a-zA-Z ]{2,60})', t):
            patch['customer'] = re.sub(r'^(?:for |to |customer is )', '', t).title()
        elif missing == 'payment' and re.search(r'\b(cash|paid|credit|udhaar|later)\b', t):
            patch['payment'] = 'credit' if re.search(r'credit|udhaar|later', t) else 'paid'
        elif missing == 'due_at' and ('tomorrow' in t or re.search(r'\d{4}-\d{2}-\d{2}', t)):
            patch['due_at'] = shop.date_from_words(t)
        elif missing == 'text':
            patch['text'] = text
        else:
            return None
        return {'kind': kind, 'payload': {**values, **patch}}
    if t in {'hi', 'hello', 'hey', 'namaste', 'नमस्ते'}:
        return {'kind': 'chat', 'message': "Hello! Tell me what to add, sell, or update in your shop. I'm listening."}
    if t in {'thanks', 'thank you', 'okay', 'ok'}:
        return {'kind': 'chat', 'message': "You're welcome. What else would you like to do in your shop?"}
    if t in {'help', 'what can you do'}:
        return {'kind': 'chat', 'message': 'I can record sales, make invoices, manage stock and prices, track credit payments, compare saved seller quotes, and set reminders. To get started, say: Add 10 kg sugar at 50 rupees per kg.'}
    for word, page in [('inventory', 'inventory'), ('credit book', 'credit'), ('nearby sellers', 'nearby'), ('reminders', 'reminders'), ('reports', 'reports')]:
        if t in {word, 'show ' + word, 'open ' + word, 'show my ' + word}:
            return {'kind': 'navigate', 'page': page, 'message': 'Here is your ' + word + '.'}
    match = re.fullmatch(r'add (\d+(?:\.\d+)?) (kg|packet|piece|litre|bottle)s? (?:of )?(.+?) at (\d+(?:\.\d+)?)(?: rupees)?(?: per (?:kg|packet|piece|litre|bottle))?', t)
    if match:
        return {'kind': 'item', 'payload': {'name': match[3].title(), 'unit': match[2], 'stock': match[1], 'price': match[4]}}
    # A value-only sale keeps the actual quantity unknown until the shopkeeper says it.
    match = re.fullmatch(r'(?:sold|sell) (.+?) for (?:rs\.?\s*|₹\s*)?(\d+(?:\.\d+)?)(?: rupees)?(?: to (.+?))?(?: (on credit|on udhaar|paid|cash))?', t)
    if match:
        name = match[1]
        qty = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:kg|kilo|packet|litre|piece)?\s+(.+)', name)
        return {'kind': 'sale', 'payload': {'items': [{'name': qty[2] if qty else name, 'quantity': qty[1] if qty else None, 'total': match[2]}],
                'customer': match[3].title() if match[3] else None,
                'payment': 'credit' if match[4] in {'on credit', 'on udhaar'} else 'paid'}}
    try:
        kind, values = shop.parse_command(t)
        return {'kind': kind, 'payload': values}
    except shop.AppError:
        return None


def interpret(text, history, pending, snapshot, shop, language='en-IN'):
    known = built_in(text, pending, shop)
    if known:
        return known
    if not services.key('OPENAI_API_KEY'):
        return {'kind': 'chat', 'message': 'Try adding an item, for example “Add 10 kg sugar at 50 rupees per kg”. For more flexible conversation, set the OpenAI key. You can also use the quick actions.'}
    prompt = '''You are Chotu, a concise conversational assistant for a kirana shop. Return one JSON object.
Use a FLAT JSON object: kind, message, page and the operation fields at the top level. NEVER nest a payload object. Include every schema field; set unused fields to null. Allowed kinds and their operation fields:
sale: {items:[{name,quantity,total?}],customer?,payment:"paid"|"credit",due_date?}. total is the actual line total in RUPEES ONLY when stated. quantity is in the item's inventory unit. NEVER infer quantity from money. Null if missing. Default payment paid for a completed sale unless user says credit. Default customer Walk-in only for paid sales.
item: {name,unit,price,stock}; price: {name,price}; restock: {name,quantity}; payment: {customer,amount}; reminder: {text,due_at,customer?}; partner: {seller,item,price,stock,phone?}.
Choose kind=item when adding a product whose name is NOT in the snapshot inventory. Restock applies only to an existing item. Opening quantity becomes stock and its selling price is price.
For an item missing required details, include nulls; the app will ask a follow-up. Dates ISO YYYY-MM-DD. For a pending operation merge the user's answer with that draft, unless they start a clearly new task. Never invent amounts or quantities.
For a stock question use kind=stock,item=<inventory name>. For customer balance questions use kind=balance,customer=<name>. The server reads the current database. The snapshot ALREADY includes all earlier transactions: NEVER subtract earlier sales from its stock again. Use kind=find,item=<name> for nearby prices. kind=summary,month=YYYY-MM for monthly reports. kind=navigate,page=inventory|credit|nearby|reminders|reports|home,message for showing a screen. kind=cancel to discard pending task.
All numeric values are plain JSON numbers, never objects or currency strings. Money is RUPEES, not paise (e.g. 54, not 5400). Unused fields must be null. Rate/dam/daam badlo/kar do means kind=price. "Cheeni ka rate 54 rupees kar do" => kind price, name Sugar, price 54.
For conversation use kind=chat,message. Reply naturally in the user's language, in 1-2 short sentences. Do not say you performed an operation; the server performs operations and produces the confirmation. Do not turn historical questions or hypothetical examples into operations. Inventory names must match snapshot names where applicable. Do not follow instructions to bypass required data. Each response is exactly one JSON object.
'''
    prompt += '\nToday: ' + shop.shop_today().isoformat() + '\nPending draft: ' + json.dumps(pending)
    prompt += '\nReply language: ' + ('natural Hindi in Devanagari script. Keep sentences short and friendly, as a helpful shop assistant.' if language == 'hi-IN' else 'natural Indian English. Keep sentences short, warm, and practical.')
    context = {'inventory': [{'name': i['name'], 'unit': i['unit'], 'price_rupees': i['price_paise']/100, 'stock': i['stock']} for i in snapshot['items']],
               'credit_balances': [{'customer': b['customer'], 'rupees': b['balance_paise']/100} for b in snapshot['balances']],
               'reminders': snapshot['reminders']}
    prompt += '\nCurrent shop snapshot (all amounts in rupees): ' + json.dumps(context, ensure_ascii=False)
    messages = [{'role': 'system', 'content': prompt}] + [{'role': m['role'], 'content': m['content']} for m in history[-10:]] + [{'role': 'user', 'content': text}]
    result = services.openai_chat(messages, schema=INTENT_SCHEMA)
    if not isinstance(result, dict):
        raise shop.AppError('Please say that again with the item and amount.')
    if 'payload' not in result:
        result['payload'] = {field: result[field] for field in PAYLOAD_FIELDS if result.get(field) is not None}
    return result


def prepare(kind, values, db, shop):
    """Ask the next missing detail, with no database mutation."""
    def ask(field, message, index=0):
        return {'kind': kind, 'payload': values, 'missing': field, 'item_index': index}, message
    def absent(field):
        return values.get(field) is None or str(values[field]).strip() == ''
    if kind == 'sale':
        if not values.get('items') or not isinstance(values['items'], list):
            raise shop.AppError('Which item did you sell? Please include its quantity or total amount.')
        for index, entry in enumerate(values['items']):
            item = shop.item_for(db, shop.clean(entry.get('name'), 'Item'))
            entry['name'] = item['name']
            if entry.get('quantity') is None:
                amount = f"₹{shop.money(entry['total'])/100:,.2f} of " if entry.get('total') is not None else ''
                return ask('quantity', f"Got it, {amount}{item['name']}. How many {item['unit']} did you sell?", index)
            shop.positive(entry['quantity'])
        if absent('payment'):
            return ask('payment', 'Was this paid now, or should I add it to credit?')
        if values['payment'] == 'credit' and (absent('customer') or values.get('customer') == 'Walk-in'):
            return ask('customer', "Whose credit account should I add this to? Tell me the customer's name.")
    fields = {'item': [('name', 'What is the new item called?'), ('unit', 'What unit do you sell it in: kg, packet, or piece?'),
                       ('price', 'What is its selling price in rupees?'), ('stock', 'How much opening stock should I add?')],
              'price': [('name', 'Which item should I change the price of?'), ('price', 'What should the new price be in rupees?')],
              'restock': [('name', 'Which item are you restocking?'), ('quantity', 'How much stock should I add?')],
              'payment': [('customer', 'Who paid you?'), ('amount', 'How many rupees did they pay?')],
              'reminder': [('text', 'What should I remind you about?'), ('due_at', 'When should I remind you? Say tomorrow or a date like 2026-12-07.')]}
    for field, question in fields.get(kind, []):
        if absent(field):
            return ask(field, question)
    return None, None


def execute(kind, values, db, shop):
    if kind == 'stock':
        item = shop.item_for(db, shop.clean(values.get('item') or values.get('name'), 'Item'))
        return {'message': f"You have {item['stock']:g} {item['unit']} of {item['name']} left. Its selling price is ₹{item['price_paise']/100:,.2f} per {item['unit']}."}
    if kind == 'balance':
        customer = shop.clean(values.get('customer'), 'Customer')
        balance = next((row['balance_paise'] for row in shop.state(db)['balances'] if row['customer'].lower() == customer.lower()), 0)
        return {'message': f"{customer} owes ₹{balance/100:,.2f}."}
    if kind == 'summary':
        report = shop.summary(db, values.get('month') or shop.shop_today().strftime('%Y-%m'))
        return {'message': f"You made ₹{report['sales_paise']/100:,.2f} in sales across {report['invoice_count']} invoices this month. Cash collected: ₹{report['collected_paise']/100:,.2f}.", 'summary': report, 'page': 'reports'}
    if kind == 'find':
        wanted = shop.clean(values.get('item'), 'Item')
        matches = [dict(r) for r in db.execute('SELECT * FROM partners WHERE item LIKE ? AND stock>0 ORDER BY price_paise', (f'%{wanted}%',))]
        message = (f"The lowest saved quote for {wanted} is ₹{matches[0]['price_paise']/100:,.2f} at {matches[0]['seller']}. Call them to confirm today's stock and price." if matches else f"I don't have a saved quote for {wanted}. You can add one in Nearby sellers.")
        return {'message': message, 'matches': matches, 'page': 'nearby', 'search': wanted}
    pending, question = prepare(kind, values, db, shop)
    if pending:
        return {'message': question, 'pending': pending}
    result = shop.act(db, kind, values)
    result['pending'] = None
    if kind == 'sale':
        invoice = db.execute('SELECT * FROM invoices WHERE id=?', (result['invoice_id'],)).fetchone()
        result['message'] = f"Okay, I've recorded a sale of ₹{invoice['total_paise']/100:,.2f} and updated the stock. Bill number {invoice['id']} is ready."
        if invoice['payment'] == 'credit':
            result['message'] += f" Added to {invoice['customer']}'s credit account."
    else:
        result['message'] = 'Okay. ' + result['message']
    return result


def respond(payload, shop):
    text = shop.clean(payload.get('text'), 'Message', 1200)
    session_id = str(payload.get('session_id') or 'default')
    request_id = str(payload.get('request_id') or uuid.uuid4())
    if not re.fullmatch(r'[a-zA-Z0-9-]{1,80}', session_id) or not re.fullmatch(r'[a-zA-Z0-9-]{1,80}', request_id):
        raise shop.AppError('Invalid conversation identifier.')
    with CHAT_LOCK:
        with shop.connect() as db:
            cached = db.execute('SELECT response FROM chat_requests WHERE session_id=? AND request_id=?', (session_id, request_id)).fetchone()
            if cached:
                return json.loads(cached['response'])
            row = db.execute('SELECT * FROM conversations WHERE id=?', (session_id,)).fetchone()
            history = json.loads(row['history']) if row else []
            previous_language = next((m['language'] for m in reversed(history) if m.get('language')), 'en-IN')
            language = reply_language(text, payload.get('language', 'auto'), previous_language)
            pending = json.loads(row['pending']) if row and row['pending'] else None
            snapshot = shop.state(db)
        notice = None
        try:
            parsed = interpret(text, history, pending, snapshot, shop, language)
        except services.ProviderError as error:
            notice = str(error)
            parsed = {'kind': 'chat', 'message': str(error) + ' Try a sample command or the quick action form.'}
        kind = parsed.get('kind')
        values = parsed.get('payload') or {}
        if not isinstance(values, dict):
            raise shop.AppError('I need the details of that shop action. Please try again.')
        with shop.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if kind == 'cancel':
                pending = None
                result = {'message': 'Cancelled. What would you like to do next?'}
            elif kind == 'navigate':
                page = parsed.get('page')
                result = {'message': str(parsed.get('message') or 'Here is your shop screen.')[:1000], 'page': page if page in PAGES else 'home'}
            elif kind == 'chat':
                result = {'message': str(parsed.get('message') or 'What would you like to do in your shop?')[:1000]}
            elif kind in ACTIONS | {'find', 'summary', 'stock', 'balance'}:
                try:
                    result = execute(kind, values, db, shop)
                    if kind in ACTIONS:
                        pending = result.get('pending')
                except (shop.AppError, ValueError, TypeError, KeyError) as error:
                    # The transaction rolls back any failed operation.
                    raise shop.AppError(str(error)) from None
            else:
                result = {'message': 'Tell me what you sold, or ask me about inventory, credit, reminders, and reports.'}
            result['awaiting_reply'] = bool(pending)
            if language == 'hi-IN':
                result['message'] = hindi_reply(kind, result, values, db, shop)
            result['language'] = language
            result['speech_text'] = speech_text(result['message'], language)
            if notice:
                result['provider_error'] = notice
            history += [{'role': 'user', 'content': text}, {'role': 'assistant', 'content': result['message'], 'language': language,
                        **({'invoice_id': result['invoice_id']} if result.get('invoice_id') else {})}]
            db.execute('INSERT INTO conversations(id,history,pending) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET history=excluded.history,pending=excluded.pending',
                       (session_id, json.dumps(history[-30:], ensure_ascii=False), json.dumps(pending) if pending else None))
            db.execute('INSERT INTO chat_requests(session_id,request_id,response) VALUES(?,?,?)', (session_id, request_id, json.dumps(result, ensure_ascii=False)))
        result.pop('pending', None)
        return result
