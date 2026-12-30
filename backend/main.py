import os
import threading
import libsql_experimental as libsql
from datetime import datetime, timezone, timedelta
import uuid
import sqlite3
import urllib.error
import urllib.request
import ssl
import certifi
import json
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from google import genai
from google.genai import types

load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "cake_studio_secret_123")
IG_ACCESS_TOKEN = os.getenv("IG_ACCESS_TOKEN")
app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

DB_PATH = "orders.db"
DEFAULT_PAYMENT_LINK = "upi://pay?pa=baker@okicici&pn=KitchenStudio"


class LibsqlRow(dict):
    def __init__(self, cols, values):
        super().__init__(zip(cols, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class LibsqlDictCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=()):
        self._cursor.execute(sql, params)
        return self

    def executemany(self, sql, seq_of_params):
        self._cursor.executemany(sql, seq_of_params)
        return self

    def fetchall(self):
        rows = self._cursor.fetchall()
        if not rows or not self._cursor.description:
            return []
        cols = [d[0] for d in self._cursor.description]
        return [LibsqlRow(cols, r) for r in rows]

    def fetchone(self):
        row = self._cursor.fetchone()
        if row is None or not self._cursor.description:
            return None
        cols = [d[0] for d in self._cursor.description]
        return LibsqlRow(cols, row)


class LibsqlConnWrapper:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return LibsqlDictCursor(self._conn.cursor())

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)

    def executemany(self, sql, seq_of_params):
        return self.cursor().executemany(sql, seq_of_params)

    def commit(self):
        self._conn.commit()
        if hasattr(self._conn, "sync"):
            self._conn.sync()

    def sync(self):
        if hasattr(self._conn, "sync"):
            self._conn.sync()

    def close(self):
        # Keep the thread-local Turso replica open across requests for fast local reads
        pass


_thread_local = threading.local()


def get_db():
    turso_url = os.getenv("TURSO_DATABASE_URL")
    turso_token = os.getenv("TURSO_AUTH_TOKEN")
    if turso_url and turso_token:
        conn = getattr(_thread_local, "turso_conn", None)
        if conn is None:
            raw_conn = libsql.connect("bakeboard.db", sync_url=turso_url, auth_token=turso_token)
            raw_conn.sync()
            conn = LibsqlConnWrapper(raw_conn)
            _thread_local.turso_conn = conn
        return conn
    conn = sqlite3.connect("orders.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            customerHandle TEXT,
            cakeSpecs TEXT,
            cakeText TEXT,
            deliveryTime TEXT,
            deliveryLocation TEXT,
            dayOffset INTEGER,
            price INTEGER,
            status TEXT,
            imageUrl TEXT
        )
    """)
    # Rolling buffer to remember the last messages of each Instagram DM thread
    conn.execute("""
        CREATE TABLE IF NOT EXISTS threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            igAccountId TEXT,
            customerId TEXT,
            sender TEXT,
            text TEXT,
            imageUrl TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        ("payment_link", DEFAULT_PAYMENT_LINK),
    )

    count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    if count == 0:
        sample_orders = [
            ("ord_1", "@meera_r", "1kg Dutch Truffle", "Happy Birthday Diya", "5:00 PM", "Peelamedu", 3, 1450, "AWAITING_PAYMENT", "https://images.unsplash.com/photo-1578985545062-69928b1d9587?w=150&q=80"),
            ("ord_2", "@ananya_k", "500g Biscoff Bento", "Congrats Grad!", "1:30 PM", "RS Puram", 0, 750, "CONFIRMED", "https://images.unsplash.com/photo-1535141192574-5d4897c12636?w=150&q=80"),
            ("ord_3", "@rohan_v", "1.5kg Ferrero Rocher", "25th Anniversary", "7:00 PM", "Saravanampatti", 1, 2100, "CONFIRMED", "https://images.unsplash.com/photo-1606890737304-57a1ca8a5b62?w=150&q=80"),
            ("ord_4", "@priya_s", "1kg Red Velvet Cream Cheese", "Merry Christmas!", "11:00 AM", "Gandhipuram", 2, 1300, "CONFIRMED", "https://images.unsplash.com/photo-1586788680434-30d324b2d46f?w=150&q=80"),
            ("ord_5", "@sid_m", "1kg Belgian Ganache", "No text", "6:00 PM", "Race Course", 1, 1500, "PAST_CUTOFF", "https://images.unsplash.com/photo-1562440499-64c9a111f713?w=150&q=80"),
        ]
        conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)", sample_orders)
    conn.commit()
    if hasattr(conn, "sync"):
        conn.sync()
    conn.close()


init_db()


class ExtractedOrder(BaseModel):
    customerHandle: str
    cakeSpecs: str
    cakeText: str
    deliveryTime: str
    deliveryLocation: str
    dayOffset: int
    price: int


class DmPayload(BaseModel):
    chatTranscript: str
    imageUrl: str = "https://images.unsplash.com/photo-1578985545062-69928b1d9587?w=150&q=80"


def get_ist_now():
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def extract_and_save_order(transcript: str, image_url: str):
    now = get_ist_now()
    d0 = now.strftime("%A, %b %d, %Y")
    d1 = (now + timedelta(days=1)).strftime("%b %d")
    d2 = (now + timedelta(days=2)).strftime("%b %d")
    d3 = (now + timedelta(days=3)).strftime("%b %d")

    prompt = f"""
    Today is {d0}.
    Extract the confirmed cake order details from this Instagram DM conversation between a baker and a customer.
    Calculate dayOffset relative to today:
    - Today ({now.strftime("%b %d")}) = 0
    - Tomorrow ({d1}) = 1
    - {d2} = 2
    - {d3} or later = 3
    If unsure, use 3.
    If no cake inscription is mentioned, set cakeText to "No text".
    If customer handle isn't visible, use "@ig_client".

    DM Transcript:
    {transcript}
    """
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ExtractedOrder,
        ),
    )
    extracted = ExtractedOrder.model_validate_json(response.text)
    new_id = f"ord_{uuid.uuid4().hex[:6]}"

    conn = get_db()
    conn.execute(
        "INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            new_id,
            extracted.customerHandle,
            extracted.cakeSpecs,
            extracted.cakeText,
            extracted.deliveryTime,
            extracted.deliveryLocation,
            extracted.dayOffset,
            extracted.price,
            "AWAITING_PAYMENT",
            image_url,
        ),
    )
    conn.commit()
    if hasattr(conn, "sync"):
        conn.sync()
    conn.close()
    return new_id, extracted


def send_instagram_reply(ig_account_id: str, recipient_id: str, reply_text: str):
    if not IG_ACCESS_TOKEN:
        print("Missing IG_ACCESS_TOKEN in .env")
        return
    url = f"https://graph.facebook.com/v21.0/{ig_account_id}/messages"
    payload = json.dumps({
        "recipient": {"id": recipient_id},
        "message": {"text": reply_text},
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {IG_ACCESS_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        ctx = ssl.create_default_context(cafile=certifi.where())
        with urllib.request.urlopen(req, context=ctx) as resp:
            print("Sent IG auto-reply:", resp.status)
    except Exception as e:
        err_body = e.read().decode("utf-8") if hasattr(e, "read") else str(e)
        print("IG auto-reply failed:", err_body)


@app.get("/api/orders")
def list_orders():
    conn = get_db()
    rows = conn.execute("SELECT * FROM orders").fetchall()
    conn.close()
    return [dict(row) for row in rows]


@app.patch("/api/orders/{order_id}/confirm")
def confirm_order(order_id: str):
    conn = get_db()
    conn.execute("UPDATE orders SET status = 'CONFIRMED' WHERE id = ?", (order_id,))
    conn.commit()
    if hasattr(conn, "sync"):
        conn.sync()
    conn.close()
    return {"ok": True, "id": order_id}


@app.post("/api/simulate-dm")
def simulate_dm(payload: DmPayload):
    if "/pay" not in payload.chatTranscript.lower():
        return {"ignored": True, "reason": "No /pay trigger found — window-shopper ignored."}
    new_id, extracted = extract_and_save_order(payload.chatTranscript, payload.imageUrl)
    return {"ignored": False, "order_id": new_id, "extracted": extracted.model_dump()}


# META WEBHOOK 1: One-time verification handshake
@app.get("/webhook/instagram")
def verify_instagram_webhook(request: Request):
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == VERIFY_TOKEN:
        return Response(content=params.get("hub.challenge"), media_type="text/plain")
    raise HTTPException(status_code=403, detail="Invalid verify token")


# META WEBHOOK 2: Receives live Instagram DM messages
@app.post("/webhook/instagram")
async def receive_instagram_dm(request: Request):
    body = await request.json()
    for entry in body.get("entry", []):
        ig_account_id = entry.get("id")
        for event in entry.get("messaging", []):
            msg = event.get("message", {})
            text = msg.get("text", "")
            is_echo = msg.get("is_echo", False)
            customer_id = event["recipient"]["id"] if is_echo else event["sender"]["id"]
            sender_role = "Baker" if is_echo else f"Customer (@ig_{customer_id[-4:]})"

            attachments = msg.get("attachments", [])
            img_url = attachments[0]["payload"]["url"] if attachments and attachments[0]["type"] == "image" else None

            if text or img_url:
                conn = get_db()
                conn.execute(
                    "INSERT INTO threads (igAccountId, customerId, sender, text, imageUrl) VALUES (?,?,?,?,?)",
                    (ig_account_id, customer_id, sender_role, text, img_url),
                )
                conn.commit()
                if hasattr(conn, "sync"):
                    conn.sync()
                conn.close()

    return {"status": "ok"}


@app.post("/api/threads/{customer_id}/preview-invoice")
def preview_invoice(customer_id: str):
    conn = get_db()
    rows = conn.execute(
        "SELECT igAccountId, sender, text, imageUrl FROM threads WHERE customerId = ? ORDER BY id DESC LIMIT 15",
        (customer_id,),
    ).fetchall()
    conn.close()

    if not rows:
        return {"error": "No messages found"}

    ig_account_id = next((r["igAccountId"] for r in rows if r["igAccountId"]), None)
    rows.reverse()
    transcript = "\n".join(f"{r['sender']}: {r['text']}" for r in rows if r["text"])
    ref_images = [r["imageUrl"] for r in rows if r["imageUrl"]]
    latest_img = ref_images[-1] if ref_images else "https://images.unsplash.com/photo-1578985545062-69928b1d9587?w=150&q=80"

    new_id, extracted = extract_and_save_order(transcript, latest_img)
    return {
        "orderId": new_id,
        "customerId": customer_id,
        "igAccountId": ig_account_id,
        "handle": f"@ig_{customer_id[-4:]}",
        "imageUrl": latest_img,
        "cakeSpecs": extracted.cakeSpecs,
        "cakeText": extracted.cakeText,
        "deliveryLocation": extracted.deliveryLocation,
        "deliveryTime": extracted.deliveryTime,
        "price": extracted.price,
    }


@app.get("/api/settings/payment-link")
def get_payment_link():
    conn = get_db()
    row = conn.execute("SELECT value FROM settings WHERE key = 'payment_link'").fetchone()
    conn.close()
    return {"paymentLink": row["value"] if row else DEFAULT_PAYMENT_LINK}


@app.put("/api/settings/payment-link")
async def update_payment_link(request: Request):
    data = await request.json()
    new_link = (data.get("paymentLink") or "").strip()
    if not new_link:
        raise HTTPException(status_code=400, detail="Payment link cannot be empty")
    conn = get_db()
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('payment_link', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (new_link,),
    )
    conn.commit()
    if hasattr(conn, "sync"):
        conn.sync()
    conn.close()
    return {"ok": True, "paymentLink": new_link}


@app.get("/api/threads")
def list_threads():
    conn = get_db()
    # Only show customers who haven't been invoiced yet (or who messaged again AFTER their last invoice)
    customers = conn.execute(
        """SELECT t.customerId, t.igAccountId
           FROM threads t
           GROUP BY t.customerId
           HAVING MAX(t.id) > COALESCE(
               (SELECT MAX(id) FROM threads t2 WHERE t2.customerId = t.customerId AND t2.sender = 'Baker_Invoice'),
               0
           )
           ORDER BY MAX(t.id) DESC"""
    ).fetchall()

    result = []
    for c in customers:
        cid = c["customerId"]
        msgs = conn.execute(
            "SELECT sender, text, imageUrl, createdAt FROM threads WHERE customerId = ? AND sender != 'Baker_Invoice' ORDER BY id ASC",
            (cid,),
        ).fetchall()
        result.append({
            "customerId": cid,
            "igAccountId": c["igAccountId"],
            "handle": f"@ig_{cid[-4:]}",
            "messages": [dict(m) for m in msgs],
        })
    conn.close()
    return result


@app.post("/api/threads/{customer_id}/send-invoice")
async def send_confirmed_invoice(customer_id: str, request: Request):
    data = await request.json()
    order_id = data.get("orderId") or f"ord_{uuid.uuid4().hex[:6]}"
    final_price = int(data.get("price") or 0)

    conn = get_db()
    setting_row = conn.execute("SELECT value FROM settings WHERE key = 'payment_link'").fetchone()
    saved_link = setting_row["value"] if setting_row else DEFAULT_PAYMENT_LINK

    conn.execute(
        """UPDATE orders
           SET cakeSpecs = ?, cakeText = ?, deliveryLocation = ?, deliveryTime = ?, price = ?, status = 'AWAITING_PAYMENT'
           WHERE id = ?""",
        (
            data["cakeSpecs"],
            data["cakeText"],
            data["deliveryLocation"],
            data["deliveryTime"],
            final_price,
            order_id,
        ),
    )
    # Mark this thread as invoiced so it disappears from "Active Inquiries"
    conn.execute(
        "INSERT INTO threads (igAccountId, customerId, sender, text) VALUES (?,?,?,?)",
        (data.get("igAccountId"), customer_id, "Baker_Invoice", f"Sent invoice for {order_id}"),
    )
    conn.commit()
    if hasattr(conn, "sync"):
        conn.sync()
    conn.close()

    inscription_line = f'"{data["cakeText"]}"' if data["cakeText"] and data["cakeText"].lower() != "no text" else "No inscription"
    reply_msg = (
        f"Here is your order summary:\n"
        f"• Cake: {data['cakeSpecs']} ({inscription_line})\n"
        f"• Delivery: {data['deliveryTime']} — {data['deliveryLocation']}\n"
        f"• Total: ₹{final_price}\n\n"
        f"Pay here to confirm your slot:\n{saved_link}"
    )
    if data.get("igAccountId"):
        send_instagram_reply(data["igAccountId"], customer_id, reply_msg)

    return {"status": "sent", "orderId": order_id}