"""Hindi replies built from the same committed ledger facts as English replies."""
from datetime import timedelta
from speech import HI_ITEMS, HI_UNITS

PAGE_NAMES = {'home': 'दुकान का मुख्य पेज', 'inventory': 'स्टॉक', 'credit': 'उधार बही',
              'nearby': 'आस-पास के दुकानदार', 'reminders': 'रिमाइंडर', 'reports': 'महीने की रिपोर्ट'}


def name_hi(name):
    return next((native for english, native in HI_ITEMS.items() if english.lower() == str(name).lower()), name)


def hindi_reply(kind, result, values, db, shop):
    draft = result.get('pending')
    if draft:
        missing = draft['missing']
        if missing == 'quantity' and kind == 'sale':
            item = draft['payload']['items'][draft.get('item_index', 0)]
            unit = shop.item_for(db, item['name'])['unit']
            amount = f"₹{shop.money(item['total'])/100:,.2f} की " if item.get('total') is not None else ''
            return f"अच्छा, {amount}{name_hi(item['name'])} बेची है। कितने {HI_UNITS.get(unit, unit)} बेचे हैं?"
        return {'customer': 'किस ग्राहक के नाम पर दर्ज करूँ?', 'payment': 'पैसे मिल गए हैं या उधार में लिखना है?',
                'name': 'कौन सा सामान जोड़ना या बदलना है?', 'unit': 'यह सामान किलो, पैकेट या पीस में बेचते हैं?',
                'price': 'इसका दाम कितने रुपये रखना है?', 'stock': 'शुरुआत में कितना स्टॉक जोड़ना है?',
                'quantity': 'कितना स्टॉक जोड़ना है?', 'amount': 'कितने रुपये मिले हैं?',
                'text': 'किस काम की याद दिलाऊँ?', 'due_at': 'कब याद दिलाना है? आप कल या कोई तारीख बता सकते हैं।'}.get(missing, 'इसकी थोड़ी और जानकारी बताइए।')
    if kind == 'sale':
        invoice = db.execute('SELECT * FROM invoices WHERE id=?', (result['invoice_id'],)).fetchone()
        message = f"ठीक है। ₹{invoice['total_paise']/100:,.2f} की बिक्री दर्ज कर दी है। स्टॉक अपडेट हो गया है और बिल नंबर {invoice['id']} तैयार है।"
        if invoice['payment'] == 'credit': message += f" रकम {invoice['customer']} की उधार बही में जोड़ दी है।"
        return message
    if kind == 'price':
        item = shop.item_for(db, values['name'])
        return f"ठीक है। {name_hi(item['name'])} का दाम अब ₹{item['price_paise']/100:,.2f} प्रति {HI_UNITS.get(item['unit'], item['unit'])} है।"
    if kind == 'restock':
        item = shop.item_for(db, values['name'])
        return f"ठीक है। {name_hi(item['name'])} के स्टॉक में {float(values['quantity']):g} {HI_UNITS.get(item['unit'], item['unit'])} जोड़ दिए हैं। अब {item['stock']:g} {HI_UNITS.get(item['unit'], item['unit'])} बाकी है।"
    if kind == 'item':
        return f"ठीक है। {name_hi(values['name'])} स्टॉक में जोड़ दिया है। दाम ₹{shop.money(values['price'])/100:,.2f} रखा है।"
    if kind in {'payment', 'balance'}:
        customer = values['customer']
        balance = next((b['balance_paise'] for b in shop.state(db)['balances'] if b['customer'].lower() == customer.lower()), 0)
        prefix = f"ठीक है। {customer} से ₹{shop.money(values['amount'])/100:,.2f} मिले हैं। " if kind == 'payment' else ''
        return prefix + f"{customer} के ₹{balance/100:,.2f} बाकी हैं।"
    if kind == 'stock':
        item = shop.item_for(db, values.get('item') or values.get('name'))
        return f"अभी {name_hi(item['name'])} का {item['stock']:g} {HI_UNITS.get(item['unit'], item['unit'])} स्टॉक है। दाम ₹{item['price_paise']/100:,.2f} प्रति {HI_UNITS.get(item['unit'], item['unit'])} है।"
    if kind == 'reminder':
        when = 'कल' if values['due_at'] == (shop.shop_today() + timedelta(days=1)).isoformat() else values['due_at']
        return f"ठीक है। {when} के लिए याद दिलाने का काम रख दिया है: {values['text']}।"
    if kind == 'reminder_done': return 'ठीक है। यह काम पूरा हुआ दर्ज कर दिया है।'
    if kind == 'summary':
        report = result['summary']
        return f"इस महीने ₹{report['sales_paise']/100:,.2f} की बिक्री हुई है और {report['invoice_count']} बिल बने हैं। ₹{report['collected_paise']/100:,.2f} मिले हैं। पूरी रिपोर्ट सामने है।"
    if kind == 'find':
        quotes = result['matches']
        if quotes:
            return f"{name_hi(values['item'])} का सबसे कम दर्ज दाम {quotes[0]['seller']} के यहाँ ₹{quotes[0]['price_paise']/100:,.2f} है। आज का भाव और स्टॉक पक्का करने के लिए उन्हें फ़ोन कर लीजिए।"
        return 'इस सामान का कोई भाव अभी दर्ज नहीं है। आस-पास के दुकानदारों वाले पेज पर जोड़ सकते हैं।'
    if kind == 'partner': return f"ठीक है। {values['seller']} का भाव दर्ज कर दिया है।"
    if kind == 'cancel': return 'ठीक है, रद्द कर दिया। अब क्या करना है?'
    if kind == 'navigate': return f"यह रही आपकी {PAGE_NAMES.get(result.get('page'), 'दुकान की जानकारी')}।"
    if kind == 'chat':
        message = result['message']
        if message.startswith('Hello!'): return 'नमस्ते! आज क्या बेचा है? स्टॉक, उधार या किसी और काम के बारे में भी बता सकते हैं।'
        if message.startswith("You're welcome"): return 'ज़रूर। दुकान का और कौन सा काम करना है?'
        if message.startswith('I can record sales'): return 'मैं बिक्री, बिल, स्टॉक, दाम और उधार का हिसाब रख सकती हूँ। याद दिलाने का काम भी कर सकती हूँ। बताइए, क्या करना है?'
    return result['message']
