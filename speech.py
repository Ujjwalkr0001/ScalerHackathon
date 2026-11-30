"""Deterministic pronunciation for money, quantities, dates and bill numbers."""
import re
from decimal import Decimal

EN_SMALL = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
EN_TENS = 'zero ten twenty thirty forty fifty sixty seventy eighty ninety'.split()
HI_SMALL = 'शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्नासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पंचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे'.split()
HI_ITEMS = {'Sugar': 'चीनी', 'Rice': 'चावल', 'Milk': 'दूध', 'Tea': 'चाय', 'Cooking oil': 'तेल', 'Salt': 'नमक', 'Atta': 'आटा'}
HI_UNITS = {'kg': 'किलो', 'packet': 'पैकेट', 'piece': 'पीस', 'litre': 'लीटर', 'bottle': 'बोतल'}


def number_words(value, language='en-IN'):
    n = int(value)
    hindi = language == 'hi-IN'
    if n < 0:
        return ('माइनस ' if hindi else 'minus ') + number_words(-n, language)
    if n < (100 if hindi else 20):
        return (HI_SMALL if hindi else EN_SMALL)[n]
    if not hindi and n < 100:
        return EN_TENS[n // 10] + (' ' + EN_SMALL[n % 10] if n % 10 else '')
    for divisor, english, native in [(10_000_000, 'crore', 'करोड़'), (100_000, 'lakh', 'लाख'), (1000, 'thousand', 'हज़ार'), (100, 'hundred', 'सौ')]:
        if n >= divisor:
            result = number_words(n // divisor, language) + ' ' + (native if hindi else english)
            if n % divisor:
                result += (' and ' if not hindi and divisor == 100 else ' ') + number_words(n % divisor, language)
            return result


def decimal_words(value, language):
    whole, _, fraction = str(value).partition('.')
    result = number_words(int(whole), language)
    fraction = fraction.rstrip('0')
    if fraction:
        result += (' दशमलव ' if language == 'hi-IN' else ' point ') + ' '.join(number_words(int(digit), language) for digit in fraction)
    return result


def money_words(value, language):
    amount = Decimal(str(value).replace(',', '')).quantize(Decimal('0.01'))
    rupees, paise = divmod(int(amount * 100), 100)
    result = number_words(rupees, language) + ((' रुपया' if rupees == 1 else ' रुपये') if language == 'hi-IN' else (' rupee' if rupees == 1 else ' rupees'))
    if paise:
        result += (' और ' if language == 'hi-IN' else ' and ') + number_words(paise, language) + (' पैसे' if language == 'hi-IN' else ' paise')
    return result


def speech_text(text, language='en-IN'):
    text = re.sub(r'₹\s*([\d,]+(?:\.\d{1,2})?)', lambda m: money_words(m[1], language), text)
    text = re.sub(r'\b(?:INR|Rs\.?|rupees)\s+([\d,]+(?:\.\d{1,2})?)', lambda m: money_words(m[1], language), text, flags=re.I)
    text = re.sub(r'(?:Invoice\s*#|Bill\s*#|invoice number\s*|bill number\s*|बिल नंबर\s*)(\d+)',
                  lambda m: ('बिल नंबर ' if language == 'hi-IN' else 'bill number ') + number_words(m[1], language), text, flags=re.I)
    months = ('जनवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर'.split() if language == 'hi-IN' else
              'January February March April May June July August September October November December'.split())
    text = re.sub(r'\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b', lambda m: number_words(m[3], language) + ' ' + months[int(m[2])-1] + ' ' + number_words(m[1], language), text)
    text = re.sub(r'\b\d+(?:\.\d+)?\b', lambda m: decimal_words(m[0], language), text)
    units = HI_UNITS if language == 'hi-IN' else {'kg': 'kilograms', 'litre': 'litre'}
    for unit, spoken in units.items():
        text = re.sub(r'\b' + unit + r'\b', spoken, text, flags=re.I)
    return text.replace('→', ' से ' if language == 'hi-IN' else ' to ').replace('·', '. ')


def reply_language(text, requested='auto', previous='en-IN'):
    if requested in {'en-IN', 'hi-IN'}:
        return requested
    if re.search(r'[\u0900-\u097f]|\b(namaste|maine|cheeni|chini|chawal|doodh|becha|bechi|karo|kardo|batao|kitna|kitni|hai|udhaar)\b', text, re.I):
        return 'hi-IN'
    if re.search(r'\b(i|sold|sell|how|what|hello|please|show|paid|price|stock)\b', text, re.I):
        return 'en-IN'
    return previous
