"""Boli Khata: a small, key-free voice-first shop ledger."""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo
import services
from assistant import respond

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
DB_PATH = DATA_DIR / "shop.db"
PORT = int(os.environ.get("PORT", "3000"))
SHOP_TZ = ZoneInfo("Asia/Kolkata")


class AppError(Exception):
    pass


def money(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            raise ValueError
        return int((amount * 100).quantize(Decimal("1")))
    except (InvalidOperation, ValueError, TypeError):
        raise AppError("Enter a valid, non-negative amount.")


def positive(value, label="Quantity"):
    try:
        number = float(value)
        if not 0 < number < 1_000_000:
            raise ValueError
        return number
    except (TypeError, ValueError):
        raise AppError(f"{label} must be greater than zero.")


def clean(value, label, limit=100):
    value = str(value or "").strip()
    if not value or len(value) > limit:
        raise AppError(f"{label} is required (up to {limit} characters).")
    return value


class ShopConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10, factory=ShopConnection)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS items (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
          unit TEXT NOT NULL, price_paise INTEGER NOT NULL, stock REAL NOT NULL,
          low_at REAL NOT NULL DEFAULT 5
        );
        CREATE TABLE IF NOT EXISTS invoices (
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, customer TEXT NOT NULL,
          total_paise INTEGER NOT NULL, payment TEXT NOT NULL,
          due_date TEXT
        );
        CREATE TABLE IF NOT EXISTS invoice_lines (
          id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL REFERENCES invoices(id),
          item_id INTEGER NOT NULL REFERENCES items(id), item_name TEXT NOT NULL,
          quantity REAL NOT NULL, unit TEXT NOT NULL, price_paise INTEGER NOT NULL,
          total_paise INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS payments (
          id INTEGER PRIMARY KEY, customer TEXT NOT NULL, amount_paise INTEGER NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reminders (
          id INTEGER PRIMARY KEY, text TEXT NOT NULL, due_at TEXT NOT NULL,
          customer TEXT, done INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS partners (
          id INTEGER PRIMARY KEY, seller TEXT NOT NULL, item TEXT NOT NULL,
          price_paise INTEGER NOT NULL, stock REAL NOT NULL, phone TEXT NOT NULL DEFAULT '',
          UNIQUE(seller, item)
        );
        CREATE TABLE IF NOT EXISTS activity (
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kind TEXT NOT NULL,
          detail TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS conversations (
          id TEXT PRIMARY KEY, history TEXT NOT NULL DEFAULT '[]', pending TEXT
        );
        CREATE TABLE IF NOT EXISTS chat_requests (
          session_id TEXT NOT NULL, request_id TEXT NOT NULL, response TEXT NOT NULL,
          PRIMARY KEY(session_id,request_id)
        );
        """)
        if db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0:
            db.executemany("INSERT INTO items(name,unit,price_paise,stock,low_at) VALUES(?,?,?,?,?)", [
                ("Sugar", "kg", 4600, 18, 5), ("Rice", "kg", 6200, 25, 6),
                ("Milk", "packet", 3000, 12, 5), ("Tea", "packet", 12000, 9, 3),
                ("Cooking oil", "litre", 15500, 4, 5), ("Salt", "kg", 2200, 16, 4),
            ])
        if db.execute("SELECT COUNT(*) FROM partners").fetchone()[0] == 0:
            db.executemany("INSERT INTO partners(seller,item,price_paise,stock,phone) VALUES(?,?,?,?,?)", [
                ("Gupta General Store", "Sugar", 4400, 30, ""),
                ("Gupta General Store", "Cooking oil", 14900, 8, ""),
                ("Asha Mart", "Sugar", 4700, 20, ""),
                ("Asha Mart", "Rice", 5900, 40, ""),
                ("Khan Kirana", "Milk", 2800, 15, ""),
            ])


def now():
    return datetime.now(SHOP_TZ).isoformat(timespec="seconds")


def shop_today():
    return datetime.now(SHOP_TZ).date()


def log(db, kind, detail):
    db.execute("INSERT INTO activity(created_at,kind,detail) VALUES(?,?,?)", (now(), kind, detail))


def item_for(db, name):
    row = db.execute("SELECT * FROM items WHERE name=? COLLATE NOCASE", (name.strip(),)).fetchone()
    if not row:
        raise AppError(f"{name.strip()} is not in your inventory. Add it first or check nearby sellers.")
    return row


def date_from_words(text):
    lower = text.lower()
    if "day after tomorrow" in lower:
        return (shop_today() + timedelta(days=2)).isoformat()
    if "tomorrow" in lower or "kal" in lower:
        return (shop_today() + timedelta(days=1)).isoformat()
    if "next week" in lower:
        return (shop_today() + timedelta(days=7)).isoformat()
    match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", text)
    if match:
        try:
            return date.fromisoformat(match.group()).isoformat()
        except ValueError:
            pass
    return shop_today().isoformat()


def act(db, kind, payload):
    if kind == "sale":
        customer = clean(payload.get("customer") or "Walk-in", "Customer")
        payment = payload.get("payment", "paid")
        if payment not in ("paid", "credit"):
            raise AppError("Payment must be paid or credit.")
        requested = payload.get("items") or []
        if not isinstance(requested, list) or not requested:
            raise AppError("Add at least one item to the sale.")
        lines = []
        for entry in requested:
            item = item_for(db, clean(entry.get("name"), "Item"))
            qty = positive(entry.get("quantity"))
            if qty > item["stock"] + 0.00001:
                raise AppError(f"Only {item['stock']:g} {item['unit']} of {item['name']} left. Check nearby sellers.")
            total = int((Decimal(str(qty)) * item["price_paise"]).quantize(Decimal("1")))
            if entry.get('total') is not None:
                total = money(entry['total'])
            lines.append((item, qty, total))
        # Repeated items in one order must not exceed the available stock.
        totals = {}
        for item, qty, _ in lines:
            totals[item["id"]] = totals.get(item["id"], 0) + qty
            if totals[item["id"]] > item["stock"] + 0.00001:
                raise AppError(f"Not enough {item['name']} in stock for this order.")
        due = payload.get("due_date") if payment == "credit" else None
        if due:
            try:
                due = date.fromisoformat(str(due)).isoformat()
            except ValueError:
                raise AppError("Use YYYY-MM-DD for the due date.")
        grand_total = sum(line[2] for line in lines)
        cursor = db.execute("INSERT INTO invoices(created_at,customer,total_paise,payment,due_date) VALUES(?,?,?,?,?)",
                            (now(), customer, grand_total, payment, due))
        invoice_id = cursor.lastrowid
        for item, qty, total in lines:
            db.execute("UPDATE items SET stock=stock-? WHERE id=?", (qty, item["id"]))
            db.execute("INSERT INTO invoice_lines(invoice_id,item_id,item_name,quantity,unit,price_paise,total_paise) VALUES(?,?,?,?,?,?,?)",
                       (invoice_id, item["id"], item["name"], qty, item["unit"],
                        round(total / qty) if total != round(qty * item['price_paise']) else item['price_paise'], total))
        log(db, "sale", f"Invoice #{invoice_id} · {customer} · ₹{grand_total / 100:,.2f}")
        return {"message": f"Invoice #{invoice_id} ready for {customer}. Total ₹{grand_total / 100:,.2f}. " +
                ("Added to their credit balance." if payment == "credit" else "Stock updated."), "invoice_id": invoice_id}

    if kind == "item":
        name = clean(payload.get("name"), "Item")
        unit = clean(payload.get("unit") or "piece", "Unit", 30)
        price = money(payload.get("price"))
        stock = float(payload.get("stock", 0))
        if not math.isfinite(stock) or stock < 0 or stock >= 1_000_000:
            raise AppError("Stock must be zero or more.")
        try:
            db.execute("INSERT INTO items(name,unit,price_paise,stock) VALUES(?,?,?,?)", (name, unit, price, stock))
        except sqlite3.IntegrityError:
            raise AppError(f"{name} already exists. Use restock or update its price.")
        log(db, "item", f"Added {name} · {stock:g} {unit}")
        return {"message": f"Added {name} with {stock:g} {unit} at ₹{price / 100:,.2f} each."}

    if kind == "restock":
        item = item_for(db, clean(payload.get("name"), "Item"))
        qty = positive(payload.get("quantity"))
        db.execute("UPDATE items SET stock=stock+? WHERE id=?", (qty, item["id"]))
        log(db, "restock", f"Restocked {item['name']} · +{qty:g} {item['unit']}")
        return {"message": f"Added {qty:g} {item['unit']} of {item['name']}."}

    if kind == "price":
        item = item_for(db, clean(payload.get("name"), "Item"))
        price = money(payload.get("price"))
        db.execute("UPDATE items SET price_paise=? WHERE id=?", (price, item["id"]))
        log(db, "price", f"{item['name']} price · ₹{item['price_paise']/100:,.2f} → ₹{price/100:,.2f}")
        return {"message": f"{item['name']} now costs ₹{price/100:,.2f} per {item['unit']}."}

    if kind == "payment":
        customer = clean(payload.get("customer"), "Customer")
        amount = money(payload.get("amount"))
        if amount == 0:
            raise AppError("Payment must be greater than zero.")
        owed = db.execute("SELECT COALESCE(SUM(total_paise),0) FROM invoices WHERE customer=? COLLATE NOCASE AND payment='credit'", (customer,)).fetchone()[0]
        paid = db.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE customer=? COLLATE NOCASE", (customer,)).fetchone()[0]
        if owed - paid <= 0:
            raise AppError(f"No unpaid balance found for {customer}.")
        if amount > owed - paid:
            raise AppError(f"{customer} owes only ₹{(owed-paid)/100:,.2f}.")
        db.execute("INSERT INTO payments(customer,amount_paise,created_at) VALUES(?,?,?)", (customer, amount, now()))
        log(db, "payment", f"{customer} paid ₹{amount/100:,.2f}")
        return {"message": f"Recorded ₹{amount/100:,.2f} from {customer}. Balance ₹{(owed-paid-amount)/100:,.2f}."}

    if kind == "reminder":
        detail = clean(payload.get("text"), "Reminder", 240)
        due = clean(payload.get("due_at"), "Due date", 20)
        try:
            date.fromisoformat(due)
        except ValueError:
            raise AppError("Use YYYY-MM-DD for the reminder date.")
        customer = str(payload.get("customer") or "").strip()[:100]
        db.execute("INSERT INTO reminders(text,due_at,customer) VALUES(?,?,?)", (detail, due, customer))
        log(db, "reminder", f"Reminder for {due} · {detail}")
        return {"message": f"Reminder set for {due}: {detail}."}

    if kind == "reminder_done":
        cursor = db.execute("UPDATE reminders SET done=1 WHERE id=? AND done=0", (payload.get("id"),))
        if cursor.rowcount == 0:
            raise AppError("Reminder not found.")
        return {"message": "Reminder completed."}

    if kind == "partner":
        seller = clean(payload.get("seller"), "Seller")
        item = clean(payload.get("item"), "Item")
        price = money(payload.get("price"))
        stock = float(payload.get("stock", 0))
        if not math.isfinite(stock) or stock < 0 or stock >= 1_000_000:
            raise AppError("Stock must be zero or more.")
        phone = re.sub(r"[^+0-9]", "", str(payload.get("phone") or ""))[:16]
        db.execute("""INSERT INTO partners(seller,item,price_paise,stock,phone) VALUES(?,?,?,?,?)
            ON CONFLICT(seller,item) DO UPDATE SET price_paise=excluded.price_paise,
            stock=excluded.stock,phone=excluded.phone""", (seller, item, price, stock, phone))
        log(db, "partner", f"Updated {seller}'s quote for {item}")
        return {"message": f"Saved {seller}'s {item} quote at ₹{price/100:,.2f}."}

    raise AppError("Unknown action.")


def parse_command(text):
    """Parse the spoken English examples without any cloud dependency."""
    original = clean(text, "Command", 400)
    t = re.sub(r"\s+", " ", original.lower().strip(" .!?"))
    t = t.replace("rupees", "").replace("rupee", "").replace("₹", "").strip()
    if re.search(r"\b(monthly|month|summary|report)\b", t):
        month = re.search(r"\b(20\d{2}-\d{2})\b", t)
        return "summary", {"month": month.group(1) if month else shop_today().strftime("%Y-%m")}
    match = re.match(r"(?:set|change|update|increase|decrease) (.+?) (?:price|rate) (?:to|at) (\d+(?:\.\d+)?)$", t)
    if not match:
        match = re.match(r"(?:set|change|update) (?:the )?price of (.+?) (?:to|at) (\d+(?:\.\d+)?)$", t)
    if match:
        return "price", {"name": match[1], "price": match[2]}
    match = re.match(r"(?:add|create) (?:new )?item (.+?) (\d+(?:\.\d+)?) (kg|kilo|litre|liter|packet|piece|pieces|unit|units|bottle|bottles)s? (?:at|for) (\d+(?:\.\d+)?)$", t)
    if match:
        return "item", {"name": match[1], "stock": match[2], "unit": match[3], "price": match[4]}
    match = re.match(r"(?:restock|add stock of|add stock for) (.+?) (?:by|with)? ?(\d+(?:\.\d+)?)$", t)
    if match:
        return "restock", {"name": match[1], "quantity": match[2]}
    match = re.match(r"(?:record )?(.+?) paid (\d+(?:\.\d+)?)$", t)
    if match:
        return "payment", {"customer": match[1].title(), "amount": match[2]}
    match = re.match(r"(?:remind me|set (?:a )?reminder) (?:on )?(tomorrow|day after tomorrow|next week|\d{4}-\d{2}-\d{2}) (?:to )?(.+)$", t)
    if match:
        return "reminder", {"due_at": date_from_words(match[1]), "text": match[2]}
    match = re.match(r"(?:find|check|compare|who has) (.+?)(?: (?:nearby|with nearby sellers|prices))?$", t)
    if match:
        return "find", {"item": match[1]}
    match = re.match(r"(?:sell|sold) (.+?) to (.+?)(?: (on credit|on udhaar|pay later|for cash|paid))?$", t)
    if match:
        customer = match[2].title()
        credit = match[3] in ("on credit", "on udhaar", "pay later")
        items = []
        for part in re.split(r"\s+and\s+|\s*,\s*", match[1]):
            item_match = re.fullmatch(r"(\d+(?:\.\d+)?) (?:(?:kg|kilo|litre|liter|packet|piece|bottle) )?(.+)", part)
            if not item_match:
                raise AppError("Say each item with a quantity, such as '2 kg sugar and 1 milk'.")
            items.append({"name": item_match[2], "quantity": item_match[1]})
        return "sale", {"customer": customer, "payment": "credit" if credit else "paid",
                        "due_date": (shop_today() + timedelta(days=7)).isoformat() if credit else None,
                        "items": items}
    raise AppError("I couldn't understand that yet. Try a sample command below or use the quick action form.")


def interpret_command(text):
    # Compatibility for callers of the original command endpoint.
    from assistant import interpret
    with connect() as db:
        parsed = interpret(text, [], None, state(db), sys.modules[__name__])
    return parsed.get('kind'), parsed.get('payload', {})


def summary(db, month):
    try:
        start = date.fromisoformat(month + "-01")
    except ValueError:
        raise AppError("Use YYYY-MM for the month.")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    rows = db.execute("SELECT * FROM invoices WHERE created_at>=? AND created_at<? ORDER BY id DESC",
                      (start.isoformat(), end.isoformat())).fetchall()
    sales = sum(r["total_paise"] for r in rows)
    credit = sum(r["total_paise"] for r in rows if r["payment"] == "credit")
    payments = db.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE created_at>=? AND created_at<?",
                          (start.isoformat(), end.isoformat())).fetchone()[0]
    top = db.execute("""SELECT item_name, SUM(quantity) AS quantity, SUM(l.total_paise) AS revenue_paise
        FROM invoice_lines l JOIN invoices i ON i.id=l.invoice_id
        WHERE i.created_at>=? AND i.created_at<? GROUP BY item_name ORDER BY revenue_paise DESC LIMIT 5""",
                     (start.isoformat(), end.isoformat())).fetchall()
    return {"month": month, "invoice_count": len(rows), "sales_paise": sales,
            "credit_sales_paise": credit, "payments_paise": payments,
            "collected_paise": sales - credit + payments, "top_items": [dict(r) for r in top],
            "invoices": [dict(r) for r in rows[:30]]}


def state(db):
    items = [dict(r) for r in db.execute("SELECT * FROM items ORDER BY name")]
    invoices = [dict(r) for r in db.execute("SELECT * FROM invoices ORDER BY id DESC LIMIT 30")]
    balances = [dict(r) for r in db.execute("""SELECT customer, SUM(change_paise) AS balance_paise FROM (
        SELECT customer,total_paise AS change_paise FROM invoices WHERE payment='credit'
        UNION ALL SELECT customer,-amount_paise FROM payments)
        GROUP BY customer COLLATE NOCASE HAVING balance_paise>0 ORDER BY balance_paise DESC""")]
    reminders = [dict(r) for r in db.execute("SELECT * FROM reminders WHERE done=0 ORDER BY due_at,id")]
    partners = [dict(r) for r in db.execute("SELECT * FROM partners ORDER BY item,price_paise")]
    activity = [dict(r) for r in db.execute("SELECT * FROM activity ORDER BY id DESC LIMIT 12")]
    today = db.execute('SELECT COALESCE(SUM(total_paise),0) AS total, COUNT(*) AS count FROM invoices WHERE created_at LIKE ?', (shop_today().isoformat() + '%',)).fetchone()
    return {"items": items, "invoices": invoices, "balances": balances,
            'today_sales_paise': today['total'], 'today_invoice_count': today['count'],
            "reminders": reminders, "partners": partners, "activity": activity,
            "summary": summary(db, shop_today().strftime("%Y-%m"))}


class Handler(BaseHTTPRequestHandler):
    def send_json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/state":
                with connect() as db:
                    return self.send_json(state(db))
            if parsed.path == '/api/config':
                return self.send_json(services.configured())
            if parsed.path == '/api/conversation':
                session_id = parse_qs(parsed.query).get('session_id', [''])[0]
                with connect() as db:
                    row = db.execute('SELECT history FROM conversations WHERE id=?', (session_id,)).fetchone()
                return self.send_json({'history': json.loads(row['history']) if row else []})
            if parsed.path == "/api/summary":
                month = parse_qs(parsed.query).get("month", [shop_today().strftime("%Y-%m")])[0]
                with connect() as db:
                    return self.send_json(summary(db, month))
            if parsed.path.startswith("/api/invoice/"):
                invoice_id = int(parsed.path.rsplit("/", 1)[-1])
                with connect() as db:
                    invoice = db.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
                    if not invoice:
                        return self.send_json({"error": "Invoice not found."}, 404)
                    lines = [dict(r) for r in db.execute("SELECT * FROM invoice_lines WHERE invoice_id=?", (invoice_id,))]
                    return self.send_json({"invoice": dict(invoice), "lines": lines})
            static_files = ("/", "/index.html", "/app.js", "/voice.js", "/recorder-worklet.js", "/style.css", "/theme.css", "/favicon.svg")
            font_files = {f"/fonts/{name}" for name in ("cormorant-400-normal.woff2", "cormorant-400-italic.woff2", "cormorant-500-normal.woff2", "montserrat-400-normal.woff2")}
            if parsed.path in static_files or parsed.path in font_files:
                name = "index.html" if parsed.path == "/" else parsed.path.lstrip("/")
                target = ROOT / "web" / name
                data = target.read_bytes()
                mime = "text/html" if name.endswith("html") else "text/javascript" if name.endswith("js") else "image/svg+xml" if name.endswith("svg") else "font/woff2" if name.endswith("woff2") else "text/css"
                self.send_response(200)
                self.send_header("Content-Type", f"{mime}; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()
                return self.wfile.write(data)
            self.send_error(404)
        except (AppError, ValueError) as exc:
            self.send_json({"error": str(exc)}, 400)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.path.startswith('/api/transcribe'):
                if not 1000 < length <= 3_000_000:
                    raise AppError('Record a voice message up to 25 seconds long.')
                language = parse_qs(urlparse(self.path).query).get('language', ['en-IN'])[0]
                return self.send_json({'text': services.transcribe(self.rfile.read(length), language)})
            if length > 100_000 or length < 1:
                raise AppError("Request is too large.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise AppError("Expected an object.")
            if self.path == '/api/chat':
                return self.send_json(respond(payload, sys.modules[__name__]))
            if self.path == '/api/speak':
                audio = services.synthesize(clean(payload.get('text'), 'Speech text', 1200), payload.get('language', 'en-IN'))
                self.send_response(200)
                self.send_header('Content-Type', 'audio/wav')
                self.send_header('Content-Length', str(len(audio)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                return self.wfile.write(audio)
            if self.path == "/api/command":
                kind, values = interpret_command(payload.get("text"))
                if kind == "summary":
                    month = values.get("month") or shop_today().strftime("%Y-%m")
                    with connect() as db:
                        result = summary(db, month)
                    return self.send_json({"message": f"{month}: {result['invoice_count']} invoices and ₹{result['sales_paise']/100:,.2f} in sales.", "summary": result})
                if kind == "find":
                    with connect() as db:
                        wanted = clean(values.get("item"), "Item")
                        matches = [dict(r) for r in db.execute("SELECT * FROM partners WHERE item LIKE ? AND stock>0 ORDER BY price_paise", (f"%{wanted}%",))]
                    message = (f"Found {len(matches)} nearby seller quote(s) for {wanted}." if matches else f"No saved nearby quote for {wanted} yet.")
                    return self.send_json({"message": message, "matches": matches})
                payload = values
            elif self.path == "/api/action":
                kind = payload.get("kind")
            else:
                return self.send_json({"error": "Not found."}, 404)
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                result = act(db, kind, payload)
            self.send_json(result)
        except (AppError, services.ProviderError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
            self.send_json({"error": str(exc)}, 400)


if __name__ == "__main__":
    init_db()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Boli Khata running at http://localhost:{PORT}", flush=True)
    server.serve_forever()
