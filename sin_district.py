"""SIN DISTRICT customer store, order tracker, and Telegram invite fulfillment.

This module is additive: it uses the existing SQLite connection and leaves FileShare
tables and handlers untouched.
"""
import asyncio
import html
import logging
import os
import secrets
import time
from weakref import WeakValueDictionary
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardMarkup
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError, NetworkError
from telegram.ext import CommandHandler, CallbackQueryHandler

import sin_fileshare_db as db
import sin_runtime
from payment import store as payment_store
from payment.factory import get_gateway
from payment.kipay import KipayError

logger = logging.getLogger("sin-district")
_MENU_LOCKS = WeakValueDictionary()
CART_KEY = "district_cart"
INVITE_TTL = max(300, int(os.getenv("DISTRICT_INVITE_TTL", "86400")))
PAYMENT_TTL_MINUTES = max(5, int(os.getenv("DISTRICT_PAYMENT_TTL_MINUTES", "15")))


def _validate_kipay_amount(amount):
    """Reject amounts outside KiPay's documented integer range before making an API call."""
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        raise KipayError("Nominal pembayaran harus berupa bilangan bulat.")
    if amount < 1000 or amount > 100_000_000:
        raise KipayError(
            "Total setelah diskon/cashback harus antara Rp1.000 dan Rp100.000.000. "
            "Kurangi cashback yang digunakan atau pilih metode pembayaran normal."
        )
    return amount


def _qris_status_caption(order):
    """Render the VIP tracker from persisted order/payment state and event timestamps."""
    order = order or {}
    status = str(order.get("status") or "awaiting_payment").lower()
    subtotal = int(order.get("subtotal") or 0)
    amount = f"Rp{subtotal:,}".replace(",", ".")
    if status in {"paid", "preparing", "delivering", "delivery_failed", "completed"}:
        status_line = "Status: ✅ <b>PEMBAYARAN BERHASIL</b>"
        progress = "🟩━━━━━━━━━━ 100%\n✅ Pembayaran Berhasil"
        activity_default = "Pembayaran berhasil diverifikasi oleh sistem."
    elif status == "expired":
        status_line = "Status: ❌ <b>PEMBAYARAN KEDALUWARSA</b>"
        progress = "🟥 Transaksi Kedaluwarsa"
        activity_default = "Batas waktu pembayaran telah berakhir."
    elif status in {"payment_failed", "cancelled"}:
        status_line = "Status: ❌ <b>PEMBAYARAN GAGAL</b>"
        progress = "🟥 Pembayaran Gagal"
        activity_default = "Sistem mendeteksi pembayaran gagal."
    else:
        status_line = "Status: ⏳ <b>MENUNGGU PEMBAYARAN</b>"
        progress = "⏳ Menunggu Pembayaran"
        activity_default = "Menunggu konfirmasi pembayaran dari sistem."

    import set_txt
    user = db.get_user(order.get("user_id")) or {}
    if status in {"paid", "preparing", "delivering", "delivery_failed", "completed"}:
        status_line = set_txt.render_text("paid", user=user, context={
            "order_id": order.get("order_ref"), "price": f"Rp{subtotal:,}", "status": status.upper()
        })
    elif status in {"payment_failed", "cancelled", "expired"}:
        status_line = set_txt.render_text("failed", user=user, context={
            "order_id": order.get("order_ref"), "price": f"Rp{subtotal:,}", "status": status.upper()
        })
    else:
        status_line = set_txt.render_text("pending", user=user, context={
            "order_id": order.get("order_ref"), "price": f"Rp{subtotal:,}", "status": status.upper()
        })

    events = order.get("events") or []
    event_status = (
        "paid" if status in {"paid", "preparing", "delivering", "delivery_failed", "completed"}
        else "expired" if status == "expired"
        else "payment_failed" if status in {"payment_failed", "cancelled"}
        else "awaiting_payment"
    )
    relevant = next((event for event in reversed(events)
                     if str(event.get("status") or "").lower() == event_status), None)
    activity = str((relevant or {}).get("note") or activity_default)
    timestamp = str((relevant or {}).get("created_at") or "")
    activity_text = html.escape(activity)
    if timestamp:
        activity_text += f"\n🕒 {html.escape(timestamp)}"

    return (
        "<b>💳 PEMBAYARAN VIP</b>\n"
        f"{status_line}\n\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "<b>📦 ORDER TRACKER</b>\n"
        "🛒 Produk: VIP\n"
        f"💰 Subtotal: {amount}\n"
        "💳 Pembayaran: QRIS\n"
        f"📊 Progress: {progress}\n\n"
        "<b>🕒 Aktivitas Terakhir:</b>\n"
        f"{activity_text}\n\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "Silakan scan QRIS di atas untuk menyelesaikan pembayaran."
    )


def _ensure_menu_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS district_menu_messages (
            user_id INTEGER NOT NULL, chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL, is_photo INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(user_id, chat_id)
        )""")


def init_db():
    with db.connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS district_products (
            product_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            price INTEGER NOT NULL CHECK(price > 0),
            chat_id TEXT NOT NULL, stock INTEGER NOT NULL DEFAULT -1,
            active INTEGER NOT NULL DEFAULT 1,
            sold_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        _ensure_menu_table(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS district_orders (
            order_ref TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
            subtotal INTEGER NOT NULL, discount INTEGER NOT NULL DEFAULT 0,
            total INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'awaiting_payment',
            payment_trx_id TEXT UNIQUE, voucher_code TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            paid_at TEXT, completed_at TEXT, admin_note TEXT,
            stock_released INTEGER NOT NULL DEFAULT 0,
            cashback_used INTEGER NOT NULL DEFAULT 0
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_district_user_orders ON district_orders(user_id,created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_menu_lookup ON district_menu_messages(chat_id,message_id)")
        order_columns = {r["name"] for r in conn.execute("PRAGMA table_info(district_orders)")}
        for name, declaration in {
            "stock_released": "INTEGER NOT NULL DEFAULT 0",
            "idempotency_key": "TEXT",
            "qris_chat_id": "INTEGER",
            "qris_message_id": "INTEGER",
            "payment_message_id": "INTEGER",
            "cancellation_requested_at": "TEXT",
            "cashback_used": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if name not in order_columns:
                conn.execute(f"ALTER TABLE district_orders ADD COLUMN {name} {declaration}")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_district_orders_idempotency ON district_orders(idempotency_key) WHERE idempotency_key IS NOT NULL")
        conn.execute("""CREATE TABLE IF NOT EXISTS district_order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_ref TEXT NOT NULL REFERENCES district_orders(order_ref),
            product_id INTEGER NOT NULL, product_name TEXT NOT NULL,
            unit_price INTEGER NOT NULL, quantity INTEGER NOT NULL,
            chat_id TEXT NOT NULL, delivery_links TEXT NOT NULL DEFAULT ''
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS district_order_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_ref TEXT NOT NULL,
            status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS district_vouchers (
            code TEXT PRIMARY KEY, discount_type TEXT NOT NULL,
            discount_value INTEGER NOT NULL, min_total INTEGER NOT NULL DEFAULT 0,
            max_uses INTEGER NOT NULL DEFAULT 0, used_count INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1, expires_at TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS district_testimonials (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_ref TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL, username TEXT, buyer_name TEXT,
            product_summary TEXT NOT NULL, quantity INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS district_cart_items (
            user_id INTEGER NOT NULL,
            mode TEXT NOT NULL CHECK(mode IN ('listvip','bulk')),
            product_id INTEGER NOT NULL REFERENCES district_products(product_id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(user_id, mode, product_id)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS district_product_confirmations (
            token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
            quoted_price INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', checkout_choice TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_district_items_ref ON district_order_items(order_ref)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_district_events_ref ON district_order_events(order_ref,id)")
        confirm_columns = {r["name"] for r in conn.execute("PRAGMA table_info(district_product_confirmations)")}
        if "checkout_choice" not in confirm_columns:
            conn.execute("ALTER TABLE district_product_confirmations ADD COLUMN checkout_choice TEXT")
        cart_columns = {r["name"] for r in conn.execute("PRAGMA table_info(district_cart_items)")}
        if "updated_at" not in cart_columns:
            conn.execute("ALTER TABLE district_cart_items ADD COLUMN updated_at TEXT")
            conn.execute("UPDATE district_cart_items SET updated_at=CURRENT_TIMESTAMP WHERE updated_at IS NULL")


def get_menu_message(user_id, chat_id):
    """Return the last known main-menu message scoped to user and chat."""
    with db.connection() as conn:
        _ensure_menu_table(conn)
        row = conn.execute(
            "SELECT message_id,is_photo FROM district_menu_messages WHERE user_id=? AND chat_id=?",
            (int(user_id), int(chat_id)),
        ).fetchone()
    return dict(row) if row else None


def is_menu_message(chat_id, message_id):
    """Return whether a message ID is currently reserved as a main menu in this chat."""
    if not chat_id or not message_id:
        return False
    with db.connection() as conn:
        _ensure_menu_table(conn)
        row = conn.execute(
            "SELECT 1 FROM district_menu_messages WHERE chat_id=? AND message_id=? LIMIT 1",
            (int(chat_id), int(message_id)),
        ).fetchone()
    return bool(row)


def save_menu_message(user_id, chat_id, message_id, is_photo=False):
    """Persist a menu pointer only after Telegram confirms the message."""
    if user_id is None or chat_id is None or not message_id:
        return False
    with db.connection() as conn:
        _ensure_menu_table(conn)
        conn.execute(
            """INSERT INTO district_menu_messages(user_id,chat_id,message_id,is_photo)
               VALUES(?,?,?,?)
               ON CONFLICT(user_id,chat_id) DO UPDATE SET
                 message_id=excluded.message_id,is_photo=excluded.is_photo,
                 updated_at=CURRENT_TIMESTAMP""",
            (int(user_id), int(chat_id), int(message_id), int(bool(is_photo))),
        )
    return True


def create_product_confirmation(user_id, product_id, quoted_price):
    token = secrets.token_urlsafe(12)
    with db.connection() as conn:
        conn.execute("UPDATE district_product_confirmations SET status='cancelled',updated_at=CURRENT_TIMESTAMP WHERE user_id=? AND status='pending'", (int(user_id),))
        conn.execute("INSERT INTO district_product_confirmations(token,user_id,product_id,quoted_price) VALUES(?,?,?,?)", (token, int(user_id), int(product_id), int(quoted_price)))
    return token


def get_product_confirmation(token, user_id):
    with db.connection() as conn:
        row = conn.execute("""SELECT * FROM district_product_confirmations WHERE token=? AND user_id=?
                              AND datetime(created_at)>=datetime('now','-30 minutes')""", (str(token), int(user_id))).fetchone()
    return dict(row) if row else None


def confirm_product_session(token, user_id, choice="normal"):
    with db.connection() as conn:
        changed = conn.execute(
            """UPDATE district_product_confirmations SET status='confirmed',checkout_choice=?,updated_at=CURRENT_TIMESTAMP
               WHERE token=? AND user_id=? AND status='pending'""",
            (str(choice), str(token), int(user_id)),
        ).rowcount
        if changed:
            return True
        row = conn.execute("SELECT status,checkout_choice FROM district_product_confirmations WHERE token=? AND user_id=?", (str(token), int(user_id))).fetchone()
        return bool(row and row["status"] == "confirmed" and row["checkout_choice"] == str(choice))

def cancel_product_session(token, user_id):
    with db.connection() as conn:
        return conn.execute("""UPDATE district_product_confirmations SET status='cancelled',updated_at=CURRENT_TIMESTAMP
                               WHERE token=? AND user_id=? AND status='pending'""", (str(token), int(user_id))).rowcount > 0


def _event(conn, order_ref, status, note=""):
    conn.execute(
        "INSERT INTO district_order_events(order_ref,status,note) VALUES(?,?,?)",
        (order_ref, status, note[:500]),
    )


def add_product(name, description, price, chat_id, stock=-1):
    name = str(name).strip()
    if not name or int(price) < 1 or not str(chat_id).strip() or int(stock) < -1:
        raise ValueError("Nama, harga, CHAT_ID, atau stok tidak valid.")
    with db.connection() as conn:
        cur = conn.execute(
            "INSERT INTO district_products(name,description,price,chat_id,stock) VALUES(?,?,?,?,?)",
            (name[:100], str(description)[:1000], int(price), str(chat_id), int(stock)),
        )
        return cur.lastrowid


def list_products(active_only=True, limit=50):
    sql = "SELECT * FROM district_products"
    if active_only:
        sql += " WHERE active=1"
    sql += " ORDER BY product_id LIMIT ?"
    with db.connection() as conn:
        return [dict(r) for r in conn.execute(sql, (int(limit),)).fetchall()]


def get_product(product_id):
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM district_products WHERE product_id=?", (int(product_id),)).fetchone()
        return dict(row) if row else None


def get_cart_items(user_id, mode):
    if mode not in {"listvip", "bulk"}:
        raise ValueError("Mode keranjang tidak valid.")
    with db.connection() as conn:
        conn.execute(
            "DELETE FROM district_cart_items WHERE user_id=? AND mode=? AND datetime(updated_at) < datetime('now','-7 days')",
            (int(user_id), mode),
        )
        rows = conn.execute(
            """SELECT c.product_id FROM district_cart_items c
               JOIN district_products p ON p.product_id=c.product_id
               WHERE c.user_id=? AND c.mode=? AND p.active=1
                 AND (p.stock=-1 OR p.stock>0)
                 AND datetime(c.updated_at) >= datetime('now','-7 days')
               ORDER BY c.created_at,c.product_id""",
            (int(user_id), mode),
        ).fetchall()
    return {str(row["product_id"]): 1 for row in rows}


def toggle_cart_item(user_id, mode, product_id):
    if mode not in {"listvip", "bulk"}:
        raise ValueError("Mode keranjang tidak valid.")
    product = get_product(product_id)
    if not product or not product["active"] or product["stock"] == 0:
        return False, "Produk tidak tersedia."
    with db.connection() as conn:
        conn.execute(
            "DELETE FROM district_cart_items WHERE user_id=? AND mode=? AND datetime(updated_at) < datetime('now','-7 days')",
            (int(user_id), mode),
        )
        exists = conn.execute(
            "SELECT 1 FROM district_cart_items WHERE user_id=? AND mode=? AND product_id=?",
            (int(user_id), mode, int(product_id)),
        ).fetchone()
        if exists:
            if mode == "bulk":
                conn.execute(
                    "DELETE FROM district_cart_items WHERE user_id=? AND mode=? AND product_id=?",
                    (int(user_id), mode, int(product_id)),
                )
                return False, "Pilihan produk dibatalkan."
            conn.execute(
                "UPDATE district_cart_items SET updated_at=CURRENT_TIMESTAMP WHERE user_id=? AND mode=? AND product_id=?",
                (int(user_id), mode, int(product_id)),
            )
            return True, "Produk sudah ada di keranjang LIST VIP."
        conn.execute(
            "INSERT INTO district_cart_items(user_id,mode,product_id) VALUES(?,?,?)",
            (int(user_id), mode, int(product_id)),
        )
    return True, "Produk ditambahkan."


def clear_cart(user_id, mode):
    if mode not in {"listvip", "bulk"}:
        raise ValueError("Mode keranjang tidak valid.")
    with db.connection() as conn:
        conn.execute(
            "DELETE FROM district_cart_items WHERE user_id=? AND mode=?",
            (int(user_id), mode),
        )


def set_stock(product_id, stock):
    if int(stock) < -1:
        raise ValueError("Stok harus -1 (unlimited) atau >= 0.")
    with db.connection() as conn:
        cur = conn.execute(
            "UPDATE district_products SET stock=?,updated_at=CURRENT_TIMESTAMP WHERE product_id=?",
            (int(stock), int(product_id)),
        )
        return cur.rowcount > 0


def create_voucher(code, discount_type, value, min_total=0, max_uses=0, expires_at=None):
    code = str(code).strip().upper()
    if not code or discount_type not in {"percent", "fixed"} or int(value) < 1:
        raise ValueError("Voucher tidak valid.")
    with db.connection() as conn:
        conn.execute(
            """INSERT INTO district_vouchers(code,discount_type,discount_value,min_total,max_uses,expires_at)
               VALUES(?,?,?,?,?,?)""",
            (code, discount_type, int(value), int(min_total), int(max_uses), expires_at),
        )


def _voucher_discount(conn, code, subtotal):
    if not code:
        return 0, None
    row = conn.execute("SELECT * FROM district_vouchers WHERE code=? AND active=1", (code.upper(),)).fetchone()
    if not row:
        raise ValueError("Kode voucher tidak ditemukan atau tidak aktif.")
    v = dict(row)
    if v["max_uses"] and v["used_count"] >= v["max_uses"]:
        raise ValueError("Kuota voucher sudah habis.")
    if subtotal < v["min_total"]:
        raise ValueError(f"Minimal belanja voucher Rp{v['min_total']:,}.")
    if v["expires_at"] and v["expires_at"] < datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"):
        raise ValueError("Voucher sudah kedaluwarsa.")
    discount = int(subtotal * v["discount_value"] / 100) if v["discount_type"] == "percent" else v["discount_value"]
    return min(subtotal, discount), v


def create_order(user_id, cart, voucher_code=None, idempotency_key=None, expected_prices=None, cashback_amount=0):
    if not cart:
        raise ValueError("Keranjang masih kosong.")
    with db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if idempotency_key:
            existing = conn.execute(
                "SELECT user_id,order_ref,subtotal,discount,total FROM district_orders WHERE idempotency_key=?",
                (str(idempotency_key),),
            ).fetchone()
            if existing:
                if existing["user_id"] != int(user_id):
                    raise ValueError("Sesi checkout tidak sesuai.")
                result = dict(existing)
                result.pop("user_id")
                result["reused"] = True
                return result
        items = []
        subtotal = 0
        for raw_id, raw_qty in cart.items():
            product = conn.execute(
                "SELECT * FROM district_products WHERE product_id=? AND active=1",
                (int(raw_id),),
            ).fetchone()
            if not product:
                raise ValueError(f"Produk #{raw_id} tidak tersedia.")
            product = dict(product)
            if expected_prices is not None:
                expected = expected_prices.get(str(raw_id))
                if expected is None or int(expected) != int(product["price"]):
                    raise ValueError(f"Harga produk #{raw_id} berubah. Silakan konfirmasi ulang.")
            qty = int(raw_qty)
            if qty < 1 or qty > 20:
                raise ValueError("Jumlah produk harus 1–20.")
            if product["stock"] != -1 and product["stock"] < qty:
                raise ValueError(f"Stok {product['name']} tidak mencukupi.")
            subtotal += product["price"] * qty
            items.append((product, qty))
        discount, voucher = _voucher_discount(conn, voucher_code, subtotal)
        payable = subtotal - discount
        cashback_amount = int(cashback_amount or 0)
        if cashback_amount < 0:
            raise ValueError("Nominal cashback tidak valid.")
        if cashback_amount >= payable and cashback_amount:
            raise ValueError("Cashback tidak boleh melebihi total tagihan; minimal pembayaran gateway harus lebih dari Rp0.")
        if cashback_amount:
            import cashback as cashback_service
            if cashback_service.setting("enabled") != "ON" or cashback_service.setting("use_enabled") != "ON":
                raise ValueError("Penggunaan cashback sedang tidak aktif.")
            # Reserve without touching the wallet. The no-op conditional UPDATE obtains
            # SQLite's write lock before checking other active reservations, preventing
            # two concurrent checkouts from pledging the same cashback balance.
            conn.execute("INSERT OR IGNORE INTO cashback_wallets(user_id,balance) VALUES(?,0)", (int(user_id),))
            conn.execute("UPDATE cashback_wallets SET updated_at=updated_at WHERE user_id=?", (int(user_id),))
            available = conn.execute(
                """SELECT w.balance-COALESCE((
                       SELECT SUM(r.amount) FROM cashback_reservations r
                       WHERE r.user_id=w.user_id AND r.state='RESERVED'
                         AND r.reservation_mode='DEFERRED'
                   ),0) AS available
                   FROM cashback_wallets w WHERE w.user_id=?""",
                (int(user_id),),
            ).fetchone()
            available_amount = int(available["available"] or 0) if available else 0
            if available_amount < int(cashback_service.setting("minimum_balance")) or available_amount < cashback_amount:
                raise ValueError("Saldo cashback tidak mencukupi atau sedang direservasi oleh order lain.")
        order_ref = "SD-" + secrets.token_hex(5).upper()
        total = payable - cashback_amount
        conn.execute(
            """INSERT INTO district_orders(
                   order_ref,user_id,subtotal,discount,total,status,voucher_code,idempotency_key,cashback_used
               ) VALUES(?,?,?,?,?,'creating_payment',?,?,?)""",
            (order_ref, int(user_id), subtotal, discount, total,
             voucher["code"] if voucher else None, idempotency_key, cashback_amount),
        )
        if cashback_amount:
            wallet_before = int(conn.execute("SELECT balance FROM cashback_wallets WHERE user_id=?", (int(user_id),)).fetchone()["balance"])
            reserved = conn.execute(
                """INSERT INTO cashback_reservations(
                       order_id,user_id,amount,balance_before,balance_after,state,reservation_mode
                   ) VALUES(?,?,?,?,?,'RESERVED','DEFERRED')""",
                (order_ref,int(user_id),cashback_amount,wallet_before,wallet_before),
            ).rowcount
            if not reserved:
                raise ValueError("Cashback gagal direservasi. Silakan ulangi checkout.")
        for product, qty in items:
            if product["stock"] != -1:
                reserved = conn.execute(
                    "UPDATE district_products SET stock=stock-?,updated_at=CURRENT_TIMESTAMP WHERE product_id=? AND stock>=?",
                    (qty, product["product_id"], qty),
                ).rowcount
                if not reserved:
                    raise ValueError(f"Stok {product['name']} baru saja berubah. Ulangi checkout.")
            conn.execute(
                """INSERT INTO district_order_items(order_ref,product_id,product_name,unit_price,quantity,chat_id)
                   VALUES(?,?,?,?,?,?)""",
                (order_ref, product["product_id"], product["name"], product["price"], qty, product["chat_id"]),
            )
        _event(conn, order_ref, "creating_payment", "Order dibuat; invoice sedang disiapkan.")
        return {"order_ref": order_ref, "subtotal": subtotal, "discount": discount, "total": total, "reused": False}


def attach_payment(order_ref, response):
    trx_id = str(response["trx_id"])
    with db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT status,user_id,total FROM district_orders WHERE order_ref=?", (str(order_ref),)
        ).fetchone()
        if not current or current["status"] not in {"creating_payment", "cancellation_requested"}:
            raise ValueError("Status pesanan berubah saat invoice dibuat.")
        if (not trx_id.strip() or response.get("status", "pending") != "pending"
                or int(response["amount"]) < current["total"]):
            raise ValueError("Invoice tidak valid.")
        payment_store.create_payment_order(
            order_ref, current["user_id"], current["total"], response, conn=conn
        )
        next_status = "cancellation_requested" if current["status"] == "cancellation_requested" else "awaiting_payment"
        conn.execute(
            """UPDATE district_orders SET payment_trx_id=?,status=?,updated_at=CURRENT_TIMESTAMP
               WHERE order_ref=?""",
            (trx_id, next_status, order_ref),
        )
        _event(conn, order_ref, next_status,
               "Invoice dibuat saat pembatalan sedang diminta." if next_status == "cancellation_requested"
               else "Invoice QRIS berhasil dibuat.")


def set_order_messages(order_ref, chat_id, qris_message_id=None, payment_message_id=None):
    with db.connection() as conn:
        conn.execute(
            """UPDATE district_orders SET
                 qris_chat_id=COALESCE(?,qris_chat_id),
                 qris_message_id=COALESCE(?,qris_message_id),
                 payment_message_id=COALESCE(?,payment_message_id),
                 updated_at=CURRENT_TIMESTAMP
               WHERE order_ref=?""",
            (chat_id, qris_message_id, payment_message_id, str(order_ref)),
        )


def _order(order_ref):
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM district_orders WHERE order_ref=?", (str(order_ref),)).fetchone()
        return dict(row) if row else None


def get_order(order_ref, user_id=None):
    with db.connection() as conn:
        sql = "SELECT * FROM district_orders WHERE order_ref=?"
        args = [str(order_ref)]
        if user_id is not None:
            sql += " AND user_id=?"
            args.append(int(user_id))
        row = conn.execute(sql, args).fetchone()
        if not row:
            return None
        result = dict(row)
        result["items"] = [dict(r) for r in conn.execute(
            "SELECT * FROM district_order_items WHERE order_ref=? ORDER BY id", (str(order_ref),)
        ).fetchall()]
        result["events"] = [dict(r) for r in conn.execute(
            "SELECT * FROM district_order_events WHERE order_ref=? ORDER BY id", (str(order_ref),)
        ).fetchall()]
        return result


def get_order_by_qris_message(user_id, chat_id, message_id):
    with db.connection() as conn:
        row = conn.execute(
            """SELECT order_ref FROM district_orders
               WHERE user_id=? AND qris_chat_id=? AND qris_message_id=?""",
            (int(user_id), int(chat_id), int(message_id)),
        ).fetchone()
    return get_order(row["order_ref"], user_id) if row else None


def list_user_orders(user_id, limit=10):
    with db.connection() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT order_ref,total,status,created_at FROM district_orders WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (int(user_id), int(limit)),
        ).fetchall()]


def list_recent_orders(limit=20):
    with db.connection() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM district_orders ORDER BY created_at DESC LIMIT ?", (int(limit),)
        ).fetchall()]


def _release_reserved_stock(conn, order_ref):
    order = conn.execute("SELECT stock_released FROM district_orders WHERE order_ref=?", (str(order_ref),)).fetchone()
    if not order or order["stock_released"]:
        return
    items = conn.execute("SELECT product_id,quantity FROM district_order_items WHERE order_ref=?", (str(order_ref),)).fetchall()
    for item in items:
        conn.execute(
            "UPDATE district_products SET stock=CASE WHEN stock=-1 THEN -1 ELSE stock+? END WHERE product_id=?",
            (item["quantity"], item["product_id"]),
        )
    conn.execute("UPDATE district_orders SET stock_released=1 WHERE order_ref=?", (str(order_ref),))


def cancel_order(order_ref, user_id):
    """Record a cancellation request; never claim the gateway invoice is void."""
    with db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM district_orders WHERE order_ref=? AND user_id=?",
            (str(order_ref), int(user_id)),
        ).fetchone()
        if not row or row["status"] not in {"creating_payment", "awaiting_payment"}:
            return False
        changed = conn.execute(
            """UPDATE district_orders
               SET status='cancellation_requested',
                   cancellation_requested_at=CURRENT_TIMESTAMP,
                   updated_at=CURRENT_TIMESTAMP
               WHERE order_ref=? AND user_id=?
                 AND status IN ('creating_payment','awaiting_payment')""",
            (str(order_ref), int(user_id)),
        ).rowcount
        if changed:
            _event(conn, order_ref, "cancellation_requested",
                   "Pelanggan meminta pembatalan; menunggu konfirmasi status gateway KiPay.")
        return bool(changed)


def mark_payment_failed(order_ref, note=""):
    import cashback
    cashback.init_db()
    with db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM district_orders WHERE order_ref=?", (str(order_ref),)).fetchone()
        if not row or row["status"] not in {"creating_payment", "awaiting_payment", "cancellation_requested"}:
            return False
        conn.execute("UPDATE district_orders SET status='payment_failed',updated_at=CURRENT_TIMESTAMP WHERE order_ref=?", (str(order_ref),))
        _release_reserved_stock(conn, order_ref)
        _event(conn, order_ref, "payment_failed", note or "Pembuatan invoice gagal.")
        cashback.release_reservation(str(order_ref), note or "Pembayaran gagal", conn=conn)
    return True


def mark_expired(order_ref):
    import cashback
    cashback.init_db()
    with db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM district_orders WHERE order_ref=?", (str(order_ref),)).fetchone()
        if not row or row["status"] not in {"awaiting_payment", "cancellation_requested"}:
            return False
        conn.execute("UPDATE district_orders SET status='expired',updated_at=CURRENT_TIMESTAMP WHERE order_ref=?", (str(order_ref),))
        _release_reserved_stock(conn, order_ref)
        _event(conn, order_ref, "expired", "Invoice kedaluwarsa.")
        cashback.release_reservation(str(order_ref), "Invoice KiPay kedaluwarsa", conn=conn)
    return True


def mark_paid(order_ref):
    """Apply the verified PAID transition and settle reserved cashback atomically."""
    # Ensure wallet/reservation schema exists before opening the order transaction.
    import cashback
    cashback.init_db()
    process_cashback = False
    with db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM district_orders WHERE order_ref=?", (str(order_ref),)).fetchone()
        if not row or row["status"] in {"cancelled", "expired", "payment_failed"}:
            return False
        if row["status"] in {"paid", "preparing", "delivering", "delivery_failed", "completed"}:
            process_cashback = True
        else:
            changed = conn.execute(
                """UPDATE district_orders SET status='paid',paid_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                   WHERE order_ref=? AND status NOT IN ('paid','preparing','delivering','delivery_failed','completed','cancelled','expired')""",
                (str(order_ref),),
            ).rowcount == 1
            if not changed:
                return False
            if row["voucher_code"]:
                conn.execute("UPDATE district_vouchers SET used_count=used_count+1 WHERE code=?", (row["voucher_code"],))
            _event(conn, order_ref, "paid", "Pembayaran terverifikasi oleh gateway.")
            conn.execute("UPDATE district_orders SET status='preparing',updated_at=CURRENT_TIMESTAMP WHERE order_ref=? AND status='paid'", (str(order_ref),))
            _event(conn, order_ref, "preparing", "Sistem menyiapkan akses produk.")
            process_cashback = True
        if process_cashback:
            # Settlement uses this same SQLite transaction as the PAID state transition.
            try:
                import cashback
                cashback.finalize_reservation(str(order_ref), conn=conn)
            except Exception:
                logger.exception("Atomic cashback settlement failed for verified paid order %s", order_ref)
                raise
    if process_cashback:
        try:
            import cashback
            cashback.apply_earned(str(order_ref))
        except Exception:
            logger.exception("Cashback earning failed for verified paid order %s", order_ref)
    return True

async def refresh_order_payment(application, order_ref):
    """Refresh an order from KiPay before rendering its progress tracker."""
    order = get_order(order_ref)
    if not order:
        return None
    payment = payment_store.get_payment_by_ref(order_ref)
    if not payment:
        return order
    logger.info("[PAYMENT] Payment verification started order_ref=%s trx_id=%s",
                order_ref, payment["trx_id"])
    response = await get_gateway().get_transaction(payment["trx_id"])
    latest = response.get("transaction") if isinstance(response, dict) else None
    if not isinstance(latest, dict):
        latest = response
    if not isinstance(latest, dict):
        raise KipayError("Respons status KiPay tidak valid.")
    if not payment_store.matches_invoice(payment, latest):
        raise KipayError("ID, nominal atau referensi order KiPay tidak cocok.")
    status = str(latest.get("status") or "").lower()
    if status not in {"pending", "paid", "expired", "failed", "cancelled", "unpaid"}:
        raise KipayError("Status transaksi dari KiPay tidak dikenali.")
    changed = payment_store.update_payment_status(payment["trx_id"], latest)
    if status != "paid" and payment_store.get_payment_by_ref(order_ref)["status"] == "paid":
        return get_order(order_ref)
    if status == "paid":
        logger.info("[PAYMENT] Payment successfully confirmed order_ref=%s trx_id=%s changed=%s",
                    order_ref, payment["trx_id"], changed)
        if order["status"] in {"cancelled", "expired", "payment_failed"}:
            if changed:
                await _notify_admins(
                    application,
                    f"⚠️ Pembayaran terlambat untuk order {order_ref} yang berstatus {order['status']}. Perlu pemeriksaan manual."
                )
        else:
            if not mark_paid(order_ref):
                return get_order(order_ref)
            try:
                import cashback
                await cashback.notify_order(application, order_ref)
            except Exception:
                logger.exception("Cashback notification retry failed after payment refresh for %s", order_ref)
            # Payment refresh is an independent success path from the webhook.
            # Publish here too; the publisher's order_ref claim makes this idempotent.
            try:
                from payment import testimonials
                await testimonials.publish_testimonial(application, order_ref)
            except Exception:
                logger.exception("Testimonial publication failed after payment refresh for %s", order_ref)
            if order["status"] not in {"completed", "delivery_failed"}:
                await deliver_paid_order(application, order_ref)
    elif status == "expired":
        mark_expired(order_ref)
    elif status in {"failed", "cancelled", "unpaid"}:
        mark_payment_failed(order_ref, f"KiPay mengonfirmasi status {status.upper()}.")
    return get_order(order_ref)


def _set_order_status(order_ref, status, note=""):
    with db.connection() as conn:
        conn.execute(
            "UPDATE district_orders SET status=?,updated_at=CURRENT_TIMESTAMP WHERE order_ref=?",
            (status, str(order_ref)),
        )
        _event(conn, order_ref, status, note)


def _progress(status):
    stages = [
        "Pesanan dibuat", "Membuat invoice", "Menunggu pembayaran",
        "Pembayaran diverifikasi", "Menyiapkan produk",
        "Mengirim produk", "Pesanan selesai",
    ]
    mapping = {
        "creating_payment": 2, "payment_failed": 2,
        "awaiting_payment": 3, "cancellation_requested": 3,
        "cancelled": 3, "expired": 3,
        "paid": 4, "preparing": 5, "delivery_failed": 6,
        "delivering": 6, "completed": 7,
    }
    current = mapping.get(status, 1)
    terminal_marks = {
        "payment_failed": "❌", "cancellation_requested": "⚠️",
        "cancelled": "⛔", "expired": "⌛",
        "delivery_failed": "⚠️",
    }
    lines = []
    for idx, label in enumerate(stages, 1):
        if status == "completed":
            mark = "✅"
        elif idx < current:
            mark = "✅"
        elif idx == current:
            mark = terminal_marks.get(status, "🔄")
        else:
            mark = "▫️"
        lines.append(f"{mark} {label}")
    return "\n".join(lines), current, len(stages)


def format_order(order):
    status = order["status"]
    progress, current, total = _progress(status)
    status_labels = {
        "creating_payment": "MENYIAPKAN INVOICE",
        "payment_failed": "INVOICE GAGAL DIBUAT",
        "awaiting_payment": "MENUNGGU PEMBAYARAN",
        "cancellation_requested": "PEMBATALAN DIMINTA — MENUNGGU KONFIRMASI GATEWAY",
        "paid": "PEMBAYARAN BERHASIL",
        "preparing": "SEDANG MENYIAPKAN AKSES",
        "delivering": "SEDANG MENGIRIM AKSES",
        "delivery_failed": "PENGIRIMAN TERKENDALA — ADMIN DIHUBUNGI",
        "completed": "PESANAN SELESAI",
        "cancelled": "PESANAN DIBATALKAN",
        "expired": "INVOICE KEDALUWARSA",
    }
    products = "\n".join(
        f"• {html.escape(i['product_name'])} × {i['quantity']} — Rp{i['unit_price'] * i['quantity']:,}"
        for i in order["items"]
    )
    payment = payment_store.get_payment_by_ref(order["order_ref"])
    payment_info = ""
    if payment:
        payment_info = (
            f"\n<b>Pembayaran</b>\n"
            f"ID Transaksi: <code>{html.escape(str(payment['trx_id']))}</code>\n"
            f"Nominal invoice: Rp{int(payment['amount']):,}\n"
            f"Status gateway: {html.escape(str(payment['status']).upper())}\n"
            f"Kedaluwarsa: {html.escape(str(payment.get('expires_at') or '-'))}\n"
        )
    events = "\n".join(
        f"• {html.escape(e['created_at'])} — {html.escape(e['status'])}: {html.escape(e['note'])}"
        for e in order["events"][-5:]
    )
    import set_txt
    owner = db.get_user(order["user_id"]) or {}
    template = set_txt.render_text("order", user=owner, context={
        "order_id": order["order_ref"],
        "product_name": ", ".join(i["product_name"] for i in order["items"]),
        "price": f"Rp{int(order['total']):,}",
        "status": status_labels.get(status, status.upper()),
    })
    return (
        template + "\n\n"
        + f"<b>SIN DISTRICT — ORDER TRACKER</b>\n"
        + f"ID: <code>{html.escape(order['order_ref'])}</code>\n"
        + f"Status: <b>{status_labels.get(status, status.upper())}</b>\n\n"
        + f"<b>Rincian produk</b>\n{products}\n\n"
        + f"Subtotal: Rp{order['subtotal']:,}\nDiskon: Rp{order['discount']:,}\n"
        + (f"Cashback digunakan: Rp{int(order.get('cashback_used') or 0):,}\n" if int(order.get("cashback_used") or 0) else "")
        + f"<b>Total pembayaran: Rp{order['total']:,}</b>\n"
        + f"{payment_info}\n"
        + f"<b>PROGRES {current}/{total}</b>\n{progress}\n\n"
        + f"<b>Aktivitas terakhir</b>\n{events or '-'}"
    )


def _button(text, callback_data, style=None):
    kwargs = {"text": text, "callback_data": callback_data}
    if style:
        kwargs["style"] = style
    return InlineKeyboardButton(**kwargs)


def _main_keyboard():
    from keyboard_layout import build_two_column_keyboard
    rows = list(build_two_column_keyboard([
        _button("LIST VIP", "district:listvip", "success"),
        _button("BORONG VIP", "district:bulk_vip", "success"),
        _button("RIWAYAT ORDER", "district:history", "success"),
        _button("HELP / CUSTOMER SERVICE", "district:help", "success"),
    ]).inline_keyboard)
    return InlineKeyboardMarkup(rows)


def _catalog_products():
    return list_products(active_only=True, limit=50)


def _cart_totals(user_id, mode):
    cart = get_cart_items(user_id, mode)
    with db.connection() as conn:
        products = [dict(row) for row in conn.execute(
            """SELECT p.* FROM district_cart_items c
               JOIN district_products p ON p.product_id=c.product_id
               WHERE c.user_id=? AND c.mode=? AND p.active=1 AND (p.stock=-1 OR p.stock>0)
               ORDER BY c.created_at,c.product_id""", (int(user_id), mode)
        ) if str(row["product_id"]) in cart]
    total = sum(int(p["price"]) for p in products)
    return cart, products, total


def _catalog_text(title, products, selected, total, mode):
    lines = [f"<b>{title}</b>", ""]
    if not products:
        lines.append("Belum ada produk aktif.")
    else:
        for p in products:
            stock = "Stok unlimited" if p["stock"] == -1 else (
                "Stok habis" if p["stock"] == 0 else f"Stok {p['stock']}"
            )
            desc = html.escape((p.get("description") or "").strip())
            lines.append(
                f"• <b>{html.escape(p['name'])}</b> — Rp{p['price']:,} ({stock})"
                + (f"\n  {desc}" if desc else "")
            )
    selected_products = [p for p in products if str(p["product_id"]) in selected]
    cart_title = "KERANJANG LIST VIP" if mode == "listvip" else "BORONG VIP — PILIHAN KAMU"
    lines.extend(["", f"<b>{cart_title}</b>"])
    if selected_products:
        lines.extend(
            f"• {html.escape(p['name'])} × 1 — Rp{p['price']:,}"
            for p in selected_products
        )
    else:
        lines.append("Belum ada produk dipilih.")
    lines.extend(["", f"Produk dipilih: {len(selected_products)}", f"<b>Total: Rp{total:,}</b>"])
    return "\n".join(lines)


def _listvip_keyboard(products, selected=None):
    from keyboard_layout import build_single_column_keyboard
    buttons = [
        _button(
            f"{product['name']} — Rp{product['price']:,}"[:36],
            f"listvip:select:{product['product_id']}", "success",
        )
        for product in products
    ]
    buttons.append(_button("KEMBALI", "listvip:back", "danger"))
    return build_single_column_keyboard(buttons)


def _bulk_keyboard(products, selected):
    from keyboard_layout import build_single_column_keyboard
    buttons = []
    for product in products:
        product_id = str(product["product_id"])
        chosen = product_id in selected
        label = ("✓ " if chosen else "") + f"{product['name']} — Rp{product['price']:,}"
        buttons.append(_button(
            label[:36], f"bulk:toggle:{product_id}",
            "success" if chosen else "primary",
        ))
    buttons.extend([
        _button("KOSONGKAN PILIHAN", "bulk:clear", "danger"),
        _button("LANJUT CHECKOUT", "bulk:checkout", "success"),
        _button("KEMBALI KE MENU SIN DISTRICT", "bulk:back", "danger"),
    ])
    return build_single_column_keyboard(buttons)

def _message_not_modified(exc):
    return isinstance(exc, BadRequest) and "message is not modified" in str(exc).lower()


async def _safe_edit_message_text(edit_method, *args, **kwargs):
    try:
        return await edit_method(*args, **kwargs)
    except BadRequest as exc:
        if _message_not_modified(exc):
            logger.info("[CALLBACK] Message not modified, safely ignored")
            owner = getattr(edit_method, "__self__", None)
            original_message = getattr(owner, "message", None)
            if original_message is not None:
                return original_message
            return SimpleNamespace(
                message_id=kwargs.get("message_id"),
                chat_id=kwargs.get("chat_id"),
                photo=None,
            )
        logger.exception("[CALLBACK] Telegram rejected message edit: %s", exc)
        raise


async def _edit_message(query, text, reply_markup=None, parse_mode=ParseMode.HTML):
    message = query.message
    try:
        if message.text is not None:
            return await message.edit_text(
                text, reply_markup=reply_markup, parse_mode=parse_mode
            )
        if message.caption is not None or message.photo or message.video or message.document:
            return await message.edit_caption(
                caption=text, reply_markup=reply_markup, parse_mode=parse_mode
            )
        raise TelegramError("Target menu message has neither text nor caption")
    except TelegramError as exc:
        if _message_not_modified(exc):
            logger.info("[CALLBACK] Message not modified, safely ignored chat_id=%s message_id=%s",
                        message.chat_id, message.message_id)
            return message
        logger.exception(
            "SIN DISTRICT menu edit failed; sending replacement chat_id=%s message_id=%s error=%s",
            message.chat_id, message.message_id, exc,
        )
        try:
            return await query.get_bot().send_message(
                chat_id=message.chat_id, text=text,
                reply_markup=reply_markup, parse_mode=parse_mode,
            )
        except TelegramError:
            logger.exception(
                "SIN DISTRICT replacement message send failed chat_id=%s after edit error=%s",
                message.chat_id, exc,
            )
            raise

async def _show_shop_menu_locked(update, context, edit=False):
    """Render the main menu and recover safely from stale Telegram message IDs."""
    import set_txt
    from bot import welcome_context
    profile = await welcome_context(context.bot, getattr(update.effective_user, "id", None))
    text = set_txt.render_text("welcome", user=update.effective_user, bot=context.bot, context=profile)
    import sin_banners
    markup = _main_keyboard()
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id if update.effective_user else None
    logger.info("USER_DATA_PROCESSED user_id=%s chat_id=%s", user_id, chat_id)
    logger.info("WELCOME_MESSAGE_BUILT user_id=%s chat_id=%s literal_backslash_n=%s literal_slash_n=%s", user_id, chat_id, "\\n" in text, "/n" in text)
    logger.info("MAIN_MENU_KEYBOARD_BUILT user_id=%s chat_id=%s button_count=%s", user_id, chat_id, sum(len(row) for row in getattr(markup, "inline_keyboard", [])))
    user_data = getattr(context, "user_data", None)

    # user_data is process-local. SQLite survives restarts and is scoped to
    # (user_id, chat_id), but its message_id is only a hint until Telegram edit succeeds.
    previous = get_menu_message(user_id, chat_id) if user_id is not None else None
    if previous and int(previous.get("message_id") or 0) > 0:
        try:
            logger.info("MAIN_MENU_SEND_ATTEMPT mode=edit user_id=%s chat_id=%s message_id=%s", user_id, chat_id, previous["message_id"])
            if previous.get("is_photo"):
                rendered = await context.bot.edit_message_caption(
                    chat_id=chat_id, message_id=previous["message_id"],
                    caption=text, reply_markup=markup, parse_mode=ParseMode.HTML,
                )
            else:
                rendered = await _safe_edit_message_text(context.bot.edit_message_text,
                    chat_id=chat_id, message_id=previous["message_id"],
                    text=text, reply_markup=markup, parse_mode=ParseMode.HTML,
                )
            message_id = getattr(rendered, "message_id", None) or previous["message_id"]
            save_menu_message(user_id, chat_id, message_id, bool(previous.get("is_photo")))
            if user_data is not None:
                user_data["sin_district_menu"] = {
                    "chat_id": chat_id, "message_id": message_id,
                    "is_photo": bool(previous.get("is_photo")),
                }
            logger.info("MAIN_MENU_SEND_SUCCESS mode=edit user_id=%s chat_id=%s message_id=%s", user_id, chat_id, message_id)
            logger.info("MAIN_MENU_MESSAGE_ID_SAVED user_id=%s chat_id=%s message_id=%s", user_id, chat_id, message_id)
            return rendered
        except BadRequest as exc:
            if _message_not_modified(exc):
                logger.info("[CALLBACK] Message not modified, safely ignored user_id=%s chat_id=%s message_id=%s",
                            user_id, chat_id, previous["message_id"])
                logger.info("MAIN_MENU_SEND_SUCCESS mode=unchanged user_id=%s chat_id=%s message_id=%s", user_id, chat_id, previous["message_id"])
                logger.info("SIN DISTRICT menu already current user_id=%s chat_id=%s message_id=%s",
                            user_id, chat_id, previous["message_id"])
                if user_data is not None:
                    user_data["sin_district_menu"] = {
                        "chat_id": chat_id, "message_id": previous["message_id"],
                        "is_photo": bool(previous.get("is_photo")),
                    }
                return SimpleNamespace(
                    message_id=previous["message_id"],
                    photo=[True] if previous.get("is_photo") else None,
                )
            logger.warning(
                "MAIN_MENU_SEND_FAILED mode=edit user_id=%s chat_id=%s message_id=%s exception=%s error=%s; sending replacement",
                user_id, chat_id, previous.get("message_id"), type(exc).__name__, str(exc),
            )
            logger.warning(
                "Stored SIN DISTRICT menu is unusable; sending replacement "
                "user_id=%s chat_id=%s message_id=%s error=%s",
                user_id, chat_id, previous.get("message_id"), exc,
            )
        except TelegramError as exc:
            logger.warning(
                "MAIN_MENU_SEND_FAILED mode=edit user_id=%s chat_id=%s message_id=%s exception=%s error=%s; sending replacement",
                user_id, chat_id, previous.get("message_id"), type(exc).__name__, str(exc),
            )

    logger.info("MAIN_MENU_SEND_ATTEMPT mode=new user_id=%s chat_id=%s", user_id, chat_id)
    try:
        rendered = await sin_banners.send_page(context.bot, chat_id, "district", text, markup)
    except Exception as exc:
        logger.exception(
            "MAIN_MENU_SEND_FAILED mode=banner user_id=%s chat_id=%s exception=%s error=%s; retrying plain text",
            user_id, chat_id, type(exc).__name__, str(exc),
        )
        try:
            rendered = await context.bot.send_message(
                chat_id=chat_id, text=text, reply_markup=markup, parse_mode=ParseMode.HTML,
            )
        except Exception as fallback_exc:
            logger.exception(
                "MAIN_MENU_SEND_FAILED mode=plain_text user_id=%s chat_id=%s exception=%s error=%s",
                user_id, chat_id, type(fallback_exc).__name__, str(fallback_exc),
            )
            raise
    if not rendered or not getattr(rendered, "message_id", None):
        logger.error("MAIN_MENU_SEND_FAILED user_id=%s chat_id=%s exception=MissingMessage message=Telegram send returned no message_id", user_id, chat_id)
        raise RuntimeError("Telegram did not return a message_id for the SIN DISTRICT menu")
    if rendered and getattr(rendered, "message_id", None):
        is_photo = bool(getattr(rendered, "photo", None))
        save_menu_message(user_id, chat_id, rendered.message_id, is_photo)
        logger.info("MAIN_MENU_MESSAGE_ID_SAVED user_id=%s chat_id=%s message_id=%s", user_id, chat_id, rendered.message_id)
        if user_data is not None:
            user_data["sin_district_menu"] = {
                "chat_id": chat_id, "message_id": rendered.message_id, "is_photo": is_photo,
            }
    logger.info("MAIN_MENU_SEND_SUCCESS mode=new user_id=%s chat_id=%s message_id=%s photo=%s",
                user_id, chat_id, getattr(rendered, "message_id", None),
                bool(getattr(rendered, "photo", None)))
    return rendered

async def show_shop_menu(update, context, edit=False):
    """Serialize menu rendering per user/chat to prevent duplicate concurrent /start sends."""
    user_id = update.effective_user.id if update.effective_user else 0
    chat_id = update.effective_chat.id
    key = (int(user_id), int(chat_id))
    lock = _MENU_LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        return await _show_shop_menu_locked(update, context, edit)


async def show_home(update, context, edit=False):
    """Backward-compatible alias for the SIN DISTRICT shop menu."""
    await show_shop_menu(update, context, edit)


async def start(update, context):
    db.register_user(update.effective_user)
    user = db.get_user(update.effective_user.id)
    if user and user.get("is_banned"):
        await update.effective_message.reply_text("⛔ Akun kamu diblokir dari penggunaan bot.")
        return
    if db.get_setting("maintenance", "OFF") == "ON":
        import bot
        if not bot.is_admin(update):
            await update.effective_message.reply_text("🛠 SIN DISTRICT sedang maintenance.")
            return
    await show_shop_menu(update, context)


def _listvip_text(products, user=None):
    """Render only the editable LIST VIP template, not the product catalog.

    Product names, prices, stock and descriptions are presented by the inline
    keyboard/product detail flow. Keeping them out of this message prevents
    stale or duplicated catalog text from appearing below custom SET TXT text.
    """
    import set_txt
    lines = [set_txt.render_text("listvip", user=user or {}), ""]
    if not products:
        lines.append("Belum ada produk aktif.")
    else:
        lines.append("Pilih produk untuk melihat foto sampel dan konfirmasi sebelum pembayaran.")
    return "\n".join(lines)


async def _render_listvip(query, user_id, context=None):
    products = _catalog_products()
    if context is None:
        await _edit_message(query, _listvip_text(products, db.get_user(user_id)), _listvip_keyboard(products))
    else:
        import sin_banners
        await sin_banners.render_page(SimpleNamespace(callback_query=query), context, "listvip",
                                      _listvip_text(products, db.get_user(user_id)), _listvip_keyboard(products), edit=True)


async def _render_bulk(query, user_id, context=None):
    products = _catalog_products()
    selected, chosen_products, total = _cart_totals(user_id, "bulk")
    text = _catalog_text("BORONG VIP — PILIH PRODUK", products, selected, total, "bulk")
    if context is None:
        await _edit_message(query, text, _bulk_keyboard(products, selected))
    else:
        import sin_banners
        await sin_banners.render_page(SimpleNamespace(callback_query=query), context, "bulkvip",
                                      text, _bulk_keyboard(products, selected), edit=True)


def _checkout_keyboard(mode):
    from keyboard_layout import build_single_column_keyboard
    back = "listvip:back" if mode == "listvip" else "bulk:back"
    return build_single_column_keyboard([
        _button("LANJUT CHECKOUT", f"{mode}:checkout", "success"),
        _button("KEMBALI KE KATALOG", back, "danger"),
    ])


async def _show_cart(query, user_id, mode):
    cart, products, total = _cart_totals(user_id, mode)
    if not products:
        text = "Keranjang masih kosong. Pilih minimal satu produk."
    else:
        title = "KERANJANG LIST VIP" if mode == "listvip" else "BORONG VIP — PILIHAN KAMU"
        lines = [f"<b>{title}</b>", ""]
        lines.extend(
            f"• {html.escape(p['name'])} × 1 — Rp{p['price']:,}"
            for p in products
        )
        lines.extend(["", f"<b>Total: Rp{total:,}</b>"])
        text = "\n".join(lines)
    await _edit_message(query, text, _checkout_keyboard(mode))


async def _show_product_confirmation(query, context, product_id, session_token=None):
    product = get_product(product_id)
    if not product or not product["active"] or product["stock"] == 0:
        await _render_listvip(query, query.from_user.id, context)
        return
    token = session_token or create_product_confirmation(query.from_user.id, product_id, product["price"])
    price = int(product["price"])
    wallet = 0
    try:
        import cashback
        if cashback.setting("enabled") == "ON" and cashback.setting("use_enabled") == "ON":
            wallet = cashback.balance(query.from_user.id)
    except Exception:
        logger.exception("Could not read cashback wallet during VIP confirmation")
    text = ("<b>🛒 KONFIRMASI PEMBELIAN</b>\n\n"
            f"📦 Produk: <b>{html.escape(product['name'])}</b>\n"
            f"💰 Harga: <b>Rp{price:,}</b>\n"
            f"👛 Saldo Cashback: <b>Rp{wallet:,}</b>\n\n"
            "Pilih metode pembayaran. Penggunaan cashback bersifat opsional.")
    rows = [[_button("💳 BAYAR NORMAL", f"listvip:confirm:{token}", "success")]]
    # KiPay requires at least Rp1,000 to create an invoice. Keep that
    # minimum payable amount when calculating the maximum usable wallet balance.
    max_cashback = min(wallet, max(0, price - 1000))
    if max_cashback > 0 and int(wallet) >= int(__import__("cashback").setting("minimum_balance")):
        rows.append([_button(f"👛 GUNAKAN CASHBACK (maks Rp{max_cashback:,})", f"listvip:confirmcash:{token}", "success")])
    rows.append([_button("BATALKAN / KEMBALI KE MENU TOKO", f"listvip:cancelconfirm:{token}", "danger")])
    keyboard = InlineKeyboardMarkup(rows)
    import sin_banners
    await sin_banners.render_page(SimpleNamespace(callback_query=query), context, "product",
                                  text, keyboard, edit=True, product_id=product_id)


async def _checkout_listvip(query, context, product_id, session_token, use_cashback=False):
    """Create a single-product order only after a persisted user confirmation."""
    user_id = query.from_user.id
    session = get_product_confirmation(session_token, user_id)
    product = get_product(product_id)
    if (not session or int(session["product_id"]) != int(product_id)
            or session["status"] not in {"pending", "confirmed"}
            or not product or not product["active"] or product["stock"] == 0):
        await _edit_message(query, "Sesi konfirmasi tidak valid atau sudah kedaluwarsa. Silakan pilih produk kembali.", _main_keyboard(), parse_mode=None)
        return
    if int(session["quoted_price"]) != int(product["price"]):
        cancel_product_session(session_token, user_id)
        await _edit_message(query, "Harga produk telah berubah. Periksa harga terbaru sebelum membayar.", _main_keyboard(), parse_mode=None)
        return
    choice = "cashback" if use_cashback else "normal"
    cashback_amount = 0
    if use_cashback:
        import cashback
        wallet = cashback.balance(user_id)
        # Leave at least Rp1,000 for the KiPay invoice; never reserve more cashback.
        cashback_amount = min(wallet, max(0, int(product["price"]) - 1000))
        if cashback_amount <= 0 or wallet < int(cashback.setting("minimum_balance")):
            await _edit_message(query, "⚠️ Saldo cashback tidak mencukupi untuk transaksi ini. Silakan bayar normal.", _main_keyboard(), parse_mode=None)
            return
    if not confirm_product_session(session_token, user_id, choice):
        await _edit_message(query, "Pilihan checkout ini sudah diproses dengan metode lain. Buka katalog untuk membuat pesanan baru.", _main_keyboard(), parse_mode=None)
        return
    key = f"listvip:{user_id}:{session_token}:{choice}"
    order = None
    invoice = None
    try:
        order = create_order(
            user_id, {str(product_id): 1}, idempotency_key=key,
            expected_prices={str(product_id): int(session["quoted_price"])},
            cashback_amount=cashback_amount,
        )
        if not order.get("reused"):
            logger.info("[ORDER] Order created: %s user_id=%s cashback_used=%s", order["order_ref"], user_id, cashback_amount)
        if order.get("reused"):
            existing = get_order(order["order_ref"], user_id)
            payment = payment_store.get_payment_by_ref(order["order_ref"])
            if payment:
                await _edit_message(
                    query,
                    format_order(existing) + "\n\nInvoice untuk tombol ini sudah pernah dibuat. Periksa status sebelum mencoba lagi.",
                    InlineKeyboardMarkup([
                        [_button("RIWAYAT / STATUS ORDER", f"district:track:{order['order_ref']}", "primary")],
                        [_button("MENU TOKO", "district:menu", "danger")],
                    ]),
                )
            else:
                await _edit_message(
                    query,
                    "Pesanan dari tombol ini sedang atau sudah pernah diproses. Tidak dibuatkan order kedua. Buka katalog baru untuk pesanan baru.",
                    InlineKeyboardMarkup([[_button("MENU TOKO", "district:menu", "danger")]]),
                    parse_mode=None,
                )
            return
        gateway = get_gateway()
        mode = os.getenv("KIPAY_MODE", "").strip().lower()
        if mode not in {"sandbox", "production"}:
            raise KipayError("KIPAY_MODE harus diatur eksplisit ke sandbox atau production.")
        _validate_kipay_amount(order["total"])
        invoice = await gateway.create_transaction(order["total"], order["order_ref"])
        trx_id = str(invoice.get("trx_id", ""))
        if mode == "sandbox" and (str(invoice.get("mode", "")).lower() != "sandbox" or not trx_id.startswith("SBX-")):
            raise KipayError("Gateway tidak mengembalikan transaksi sandbox yang valid.")
        if mode == "production" and (str(invoice.get("mode", "")).lower() == "sandbox" or trx_id.startswith("SBX-")):
            raise KipayError("Transaksi sandbox ditolak karena KIPAY_MODE=production.")
        if int(invoice.get("amount") or 0) < order["total"]:
            raise KipayError("Nominal invoice lebih kecil dari total order.")
        attach_payment(order["order_ref"], invoice)
        latest_order = _order(order["order_ref"])
        if latest_order and latest_order["status"] == "cancellation_requested":
            await _notify_admins(context.application, f"Invoice KiPay {order['order_ref']} dibuat ketika pembatalan sedang diminta. Invoice belum dapat dibatalkan otomatis.")
            await _edit_message(
                query,
                "Permintaan pembatalan sudah tercatat. Invoice tidak ditampilkan dan status menunggu konfirmasi KiPay; integrasi ini belum mendukung void invoice.",
                InlineKeyboardMarkup([[_button("MENU TOKO", "district:menu", "danger")]]),
                parse_mode=None,
            )
            return
        clear_cart(user_id, "listvip")
        qr = await gateway.get_qr_png(trx_id)
        latest_order = _order(order["order_ref"])
        if not latest_order or latest_order["status"] != "awaiting_payment":
            await _notify_admins(context.application, f"Order {order['order_ref']} berubah status sebelum QRIS ditampilkan; QRIS tidak dikirim.")
            await _edit_message(query, "Status pesanan berubah sebelum QRIS ditampilkan. Hubungi admin jika perlu pemeriksaan.", InlineKeyboardMarkup([[_button("MENU TOKO", "district:menu", "danger")]]), parse_mode=None)
            return
        caption = _qris_status_caption(get_order(order["order_ref"], user_id))
        from io import BytesIO
        photo = BytesIO(qr)
        photo.name = "sin-district-qris.png"
        from keyboard_layout import build_keyboard
        kb = build_keyboard([
            [
                _button("CEK STATUS ORDER", f"district:track:{order['order_ref']}", "primary"),
                _button("BATALKAN PESANAN DAN MENU TOKO", f"district:cancel:{order['order_ref']}", "danger"),
            ],
            [_button("MENU TOKO", "district:menu", "danger")],
        ])
        qris_message = await query.message.reply_photo(
            photo=photo, caption=caption, parse_mode=ParseMode.HTML, reply_markup=kb
        )
        set_order_messages(order["order_ref"], query.message.chat_id, qris_message_id=qris_message.message_id)
        import set_txt
        payment_text = set_txt.render_text("payment", user=query.from_user, bot=context.bot, context={
            "order_id": order["order_ref"], "product_name": "LIST VIP",
            "price": f"Rp{int(order['total']):,}", "status": "PENDING",
        })
        instruction = await _edit_message(query, payment_text, parse_mode=ParseMode.HTML)
        set_order_messages(order["order_ref"], query.message.chat_id, payment_message_id=instruction.message_id)
        sin_runtime.schedule(query.message.chat_id, instruction.message_id, 10)
        if _order(order["order_ref"])["status"] != "awaiting_payment":
            try:
                await context.bot.delete_message(query.message.chat_id, qris_message.message_id)
            except TelegramError:
                logger.warning("Could not remove QRIS after concurrent cancellation for %s", order["order_ref"], exc_info=True)
            await _safe_edit_message_text(context.bot.edit_message_text,
                chat_id=query.message.chat_id, message_id=instruction.message_id,
                text="Permintaan pembatalan sedang diproses.\n\nSIN DISTRICT — DIGITAL STORE",
                reply_markup=_main_keyboard(),
            )
    except (ValueError, KipayError, TelegramError) as exc:
        if order and not payment_store.get_payment_by_ref(order["order_ref"]):
            mark_payment_failed(order["order_ref"], str(exc))
            invoice = None
        logger.exception("Direct LIST VIP payment failed")
        if order and invoice is not None:
            await _notify_admins(context.application, f"QRIS gagal ditampilkan untuk {order['order_ref']} ({invoice.get('trx_id', '-')}); periksa status KiPay.")
            message = f"Invoice <code>{order['order_ref']}</code> sudah dibuat, tetapi QRIS gagal ditampilkan. Jangan membuat pembayaran kedua."
            markup = InlineKeyboardMarkup([
                [_button("RIWAYAT / STATUS ORDER", f"district:track:{order['order_ref']}", "primary")],
                [_button("MENU TOKO", "district:menu", "danger")],
            ])
        else:
            message = (
                "Pembayaran belum berhasil dibuat. Silakan coba kembali dari katalog.\n"
                f"Detail: {html.escape(str(exc))[:250]}"
            )
            markup = InlineKeyboardMarkup([[_button("MENU TOKO", "district:menu", "danger")]])
        await _edit_message(query, message, markup)


async def _checkout(query, context, mode="bulk"):
    user_id = query.from_user.id
    cart = get_cart_items(user_id, mode)
    if not cart:
        await _edit_message(
            query,
            "Keranjang masih kosong. Pilih minimal satu produk terlebih dahulu.",
            _checkout_keyboard(mode),
            parse_mode=None,
        )
        return
    order = None
    invoice = None
    voucher = context.user_data.get("district_voucher")
    try:
        # create_order re-reads current prices, active state and stock in one DB transaction.
        key = f"bulk:{user_id}:{query.id}"
        order = create_order(user_id, cart, voucher, idempotency_key=key)
        if order["reused"]:
            await _edit_message(query, "Checkout ini sudah diproses. Periksa riwayat order.", _main_keyboard())
            return
        logger.info("[ORDER] Order created: %s user_id=%s", order["order_ref"], user_id)
        gateway = get_gateway()
        payment_mode = os.getenv("KIPAY_MODE", "").strip().lower()
        if payment_mode not in {"sandbox", "production"}:
            raise KipayError("KIPAY_MODE harus diatur eksplisit ke sandbox atau production.")
        _validate_kipay_amount(order["total"])
        invoice = await gateway.create_transaction(order["total"], order["order_ref"])
        if payment_mode == "sandbox" and (
            str(invoice.get("mode", "")).lower() != "sandbox"
            or not str(invoice.get("trx_id", "")).startswith("SBX-")
        ):
            raise KipayError("Gateway tidak mengembalikan transaksi sandbox yang valid.")
        if payment_mode == "production" and (
            str(invoice.get("mode", "")).lower() == "sandbox"
            or str(invoice.get("trx_id", "")).startswith("SBX-")
        ):
            raise KipayError("Transaksi sandbox ditolak karena KIPAY_MODE=production.")
        if int(invoice.get("amount") or 0) < order["total"]:
            raise KipayError("Nominal invoice lebih kecil dari total order.")
        attach_payment(order["order_ref"], invoice)
        # Once the invoice exists, prevent a second checkout even if QR retrieval fails.
        clear_cart(user_id, mode)
        context.user_data.pop("district_voucher", None)
        qr = await gateway.get_qr_png(invoice["trx_id"])
        latest_order = _order(order["order_ref"])
        if not latest_order or latest_order["status"] != "awaiting_payment":
            await _notify_admins(context.application, f"Order {order['order_ref']} berubah status sebelum QRIS ditampilkan; QRIS tidak dikirim.")
            await _edit_message(query, "Status pesanan berubah sebelum QRIS ditampilkan. Hubungi admin jika perlu pemeriksaan.", InlineKeyboardMarkup([[_button("MENU TOKO", "district:menu", "danger")]]), parse_mode=None)
            return
        expires = invoice.get("expires_at") or "-"
        caption = _qris_status_caption(get_order(order["order_ref"], user_id))
        from io import BytesIO
        photo = BytesIO(qr)
        photo.name = "sin-district-qris.png"
        from keyboard_layout import build_keyboard
        kb = build_keyboard([
            [
                _button("CEK STATUS ORDER", f"district:track:{order['order_ref']}", "primary"),
                _button("BATALKAN PESANAN DAN MENU TOKO", f"district:cancel:{order['order_ref']}", "danger"),
            ],
            [_button("MENU TOKO", "district:menu", "danger")],
        ])
        qris_message = await query.message.reply_photo(
            photo=photo, caption=caption, parse_mode=ParseMode.HTML, reply_markup=kb
        )
        set_order_messages(order["order_ref"], query.message.chat_id,
                           qris_message_id=qris_message.message_id)
        import set_txt
        payment_text = set_txt.render_text("payment", user=query.from_user, bot=context.bot, context={
            "order_id": order["order_ref"], "product_name": "LIST VIP",
            "price": f"Rp{int(order['total']):,}", "status": "PENDING",
        })
        instruction = await _safe_edit_message_text(
            query.edit_message_text, payment_text, parse_mode=ParseMode.HTML,
        )
        set_order_messages(order["order_ref"], query.message.chat_id,
                           payment_message_id=instruction.message_id)
        sin_runtime.schedule(query.message.chat_id, instruction.message_id, 10)
        if _order(order["order_ref"])["status"] != "awaiting_payment":
            try:
                await context.bot.delete_message(query.message.chat_id, qris_message.message_id)
            except TelegramError:
                logger.warning("Could not remove QRIS after concurrent cancellation for %s", order["order_ref"], exc_info=True)
            await _safe_edit_message_text(context.bot.edit_message_text,
                chat_id=query.message.chat_id, message_id=instruction.message_id,
                text="Permintaan pembatalan sedang diproses.\n\nSIN DISTRICT — DIGITAL STORE",
                reply_markup=_main_keyboard(),
            )
    except (ValueError, KipayError, TelegramError) as exc:
        if order and not payment_store.get_payment_by_ref(order["order_ref"]):
            mark_payment_failed(order["order_ref"], str(exc))
            invoice = None
        logger.exception("District checkout failed")
        if order and invoice is not None:
            await _notify_admins(
                context.application,
                f"QR image gagal dikirim untuk order {order['order_ref']} (trx {invoice.get('trx_id', '-')}). Periksa KiPay sebelum pelanggan membuat order baru."
            )
            message = (
                f"Invoice <code>{order['order_ref']}</code> sudah dibuat, tetapi gambar QRIS gagal dimuat. "
                "Jangan membuat pembayaran kedua. Hubungi Help Center dan sertakan ID pesanan."
            )
        else:
            message = (
                "Checkout belum berhasil dibuat. Stok yang sempat dicadangkan sudah dilepas.\n"
                f"Detail: {html.escape(str(exc))[:250]}"
            )
        await _edit_message(
            query, message,
            InlineKeyboardMarkup([[_button("KEMBALI KE KERANJANG", f"{mode}:back")]])
        )


async def callback(update, context):
    q = update.callback_query
    if not q or not q.data:
        return
    # Inline keyboards are intended for the private bot chat. Reject forwarded
    # keyboards so another account cannot mutate the original owner's cart.
    if not q.message or q.message.chat_id != q.from_user.id:
        await q.answer("Menu ini hanya dapat digunakan oleh pemilik chat.", show_alert=True)
        return
    user = db.get_user(q.from_user.id)
    if user and user.get("is_banned"):
        await q.answer("Akun diblokir.", show_alert=True)
        return
    if db.get_setting("maintenance", "OFF") == "ON":
        import bot
        if not bot.is_admin(update):
            await q.answer("SIN DISTRICT sedang maintenance.", show_alert=True)
            return
    parts = q.data.split(":")
    namespace = parts[0]
    action = parts[1] if len(parts) > 1 else ""

    if namespace == "district":
        if action == "cancel":
            pass
        else:
            await q.answer()
        if action == "menu":
            related_order = (
                get_order_by_qris_message(q.from_user.id, q.message.chat_id, q.message.message_id)
                if q.message.photo else None
            )
            if related_order and related_order.get("payment_message_id"):
                import sin_banners
                await sin_banners.send_page(
                    context.bot, q.message.chat_id, "district",
                    "<b>SIN DISTRICT — DIGITAL STORE</b>\nPilih layanan toko yang ingin kamu gunakan.",
                    _main_keyboard(),
                )
                try:
                    await context.bot.delete_message(
                        related_order["qris_chat_id"], related_order["payment_message_id"]
                    )
                except TelegramError:
                    logger.info("Could not remove previous invoice instruction for %s", related_order["order_ref"])
            else:
                await show_shop_menu(update, context, True)
        elif action == "listvip":
            context.user_data["district_cart_mode"] = "listvip"
            clear_cart(q.from_user.id, "listvip")
            await _render_listvip(q, q.from_user.id, context)
        elif action == "bulk_vip":
            context.user_data["district_cart_mode"] = "bulk"
            await _render_bulk(q, q.from_user.id, context)
        elif action == "history":
            rows = list_user_orders(q.from_user.id)
            order_buttons = [_button(f"{r['order_ref']} | Rp{r['total']:,} | {r['status']}", f"district:track:{r['order_ref']}", "primary") for r in rows]
            from keyboard_layout import build_single_column_keyboard
            kb = build_single_column_keyboard(order_buttons + [_button("KEMBALI", "district:menu", "danger")])
            await _edit_message(q, "<b>RIWAYAT ORDER</b>\nPilih pesanan untuk melihat progres.", kb)
        elif action == "help":
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("HUBUNGI ADMIN", url="https://t.me/sinserviceorder", style="danger")],
                [_button("KEMBALI", "district:menu", "danger")],
            ])
            import set_txt
            help_text = set_txt.render_text("help", user=q.from_user, bot=context.bot)
            await _edit_message(q, help_text, kb, parse_mode=ParseMode.HTML)
        elif action == "track" and len(parts) == 3:
            order = get_order(parts[2], q.from_user.id)
            if not order:
                await _edit_message(q, "Pesanan tidak ditemukan.", _main_keyboard(), parse_mode=None)
                return
            try:
                order = await refresh_order_payment(context.application, parts[2])
            except (KipayError, TelegramError, ValueError):
                logger.exception("Could not refresh District order %s", parts[2])
                order = get_order(parts[2], q.from_user.id)
            kb = InlineKeyboardMarkup([
                [_button("REFRESH STATUS", f"district:track:{parts[2]}", "primary")],
                [_button("MENU TOKO", "district:menu", "danger")],
            ])
            if q.message.photo and order.get("qris_message_id") == q.message.message_id:
                # Serialize repeated taps and edit only the caption of this existing QRIS photo.
                lock = _MENU_LOCKS.setdefault(f"qris-status:{parts[2]}", asyncio.Lock())
                async with lock:
                    latest_order = get_order(parts[2], q.from_user.id)
                    try:
                        await context.bot.edit_message_caption(
                            chat_id=q.message.chat_id,
                            message_id=q.message.message_id,
                            caption=_qris_status_caption(latest_order),
                            parse_mode=ParseMode.HTML,
                            reply_markup=kb,
                        )
                    except BadRequest as exc:
                        if "message is not modified" not in str(exc).lower():
                            raise
            else:
                await _edit_message(q, format_order(order), kb)
        elif action == "cancel" and len(parts) == 3:
            order_ref = parts[2]
            order = get_order(order_ref, q.from_user.id)
            if not order:
                await q.answer("Pesanan tidak ditemukan atau bukan milikmu.", show_alert=True)
                return
            await q.answer("Memeriksa status pembayaran...")
            payment = payment_store.get_payment_by_ref(order_ref)
            gateway_status = None
            if payment:
                try:
                    response = await get_gateway().get_transaction(payment["trx_id"])
                    latest = response.get("transaction", response) if isinstance(response, dict) else None
                    if not payment_store.matches_invoice(payment, latest):
                        raise KipayError("Data transaksi KiPay tidak cocok.")
                    gateway_status = str(latest.get("status") or "").lower()
                    if gateway_status not in {"pending", "paid", "expired"}:
                        raise KipayError("Status transaksi KiPay tidak dikenali.")
                    payment_store.update_payment_status(payment["trx_id"], latest)
                    gateway_status = payment_store.get_payment_by_ref(order_ref)["status"]
                except (KipayError, TelegramError, ValueError):
                    logger.exception("Unable to verify KiPay before cancellation: %s", order_ref)
                    gateway_status = "unknown"
            if gateway_status == "paid":
                # Dispatch once after re-reading the order below.
                if mark_paid(order_ref):
                    result_text = "Pembayaran berhasil. Pesanan tetap diproses."
                else:
                    result_text = "Pembayaran terlambat. Hubungi admin untuk pemeriksaan."
            elif gateway_status == "expired":
                mark_expired(order_ref)
                result_text = "KiPay mengonfirmasi invoice telah kedaluwarsa. Pesanan ditutup."
            elif order["status"] in {"creating_payment", "awaiting_payment"}:
                requested = cancel_order(order_ref, q.from_user.id)
                latest_status = get_order(order_ref, q.from_user.id)["status"]
                if not requested and latest_status in {"paid", "preparing", "delivering", "delivery_failed", "completed"}:
                    result_text = "Pembayaran berhasil terdeteksi bersamaan dengan pembatalan. Pesanan tetap diproses."
                    # Fulfilment is invoked once after the final status re-read below.
                else:
                    mode_to_clear = "listvip" if (order.get("idempotency_key") or "").startswith("listvip:") else "bulk"
                    clear_cart(q.from_user.id, mode_to_clear)
                    context.user_data.pop("district_voucher", None)
                    context.user_data.pop("district_cart_mode", None)
                    result_text = (
                        "Permintaan pembatalan tercatat. KiPay belum menyediakan endpoint pembatalan invoice pada integrasi ini; "
                        "invoice belum dapat dinyatakan batal di gateway. Jangan lakukan pembayaran. Status akan diperbarui "
                        "setelah KiPay mengonfirmasi kedaluwarsa."
                    )
            elif order["status"] == "cancellation_requested":
                result_text = "Pembatalan sudah diminta dan menunggu konfirmasi KiPay."
            else:
                result_text = "Pesanan tidak dapat dibatalkan pada status saat ini."
            latest_order = get_order(order_ref, q.from_user.id)
            qris_chat_id = (latest_order or {}).get("qris_chat_id") or q.message.chat_id
            qris_message_id = (latest_order or {}).get("qris_message_id")
            if qris_message_id:
                try:
                    await context.bot.delete_message(chat_id=qris_chat_id, message_id=qris_message_id)
                except TelegramError:
                    logger.warning("Could not delete QRIS message for %s", order_ref, exc_info=True)
            elif q.message.photo:
                try:
                    await q.message.delete()
                except TelegramError:
                    logger.warning("Could not delete legacy QRIS message for %s", order_ref, exc_info=True)
            # Re-read after the gateway request and local CAS. A concurrent paid webhook
            # always wins over the cancellation UI and is never presented as cancelled.
            latest_order = get_order(order_ref, q.from_user.id)
            if latest_order and latest_order["status"] in {"paid", "preparing", "delivering", "delivery_failed", "completed"}:
                result_text = "Pembayaran berhasil terdeteksi. Pesanan tetap diproses dan tidak dibatalkan."
                try:
                    from payment import testimonials
                    await testimonials.publish_testimonial(context.application, order_ref)
                except Exception:
                    logger.exception("Testimonial publication failed after paid cancellation race for %s", order_ref)
                if latest_order["status"] in {"paid", "preparing"}:
                    await deliver_paid_order(context.application, order_ref)
            page_text = (
                f"<b>{html.escape(result_text)}</b>\n\n"
                "<b>SIN DISTRICT — DIGITAL STORE</b>\nPilih layanan toko yang ingin kamu gunakan."
            )
            import sin_banners
            await sin_banners.send_page(
                context.bot, qris_chat_id, "district", page_text, _main_keyboard()
            )
            if latest_order and latest_order.get("payment_message_id"):
                try:
                    await context.bot.delete_message(
                        chat_id=qris_chat_id, message_id=latest_order["payment_message_id"]
                    )
                except TelegramError:
                    logger.info("Could not remove previous invoice instruction for %s", order_ref, exc_info=True)
        else:
            await _edit_message(q, "Aksi menu tidak dikenal.", _main_keyboard(), parse_mode=None)

    elif namespace == "listvip":
        await q.answer()
        if action == "select" and len(parts) == 3 and parts[2].isdigit():
            await _show_product_confirmation(q, context, int(parts[2]))
        elif action in {"confirm", "confirmcash"} and len(parts) == 3:
            session = get_product_confirmation(parts[2], q.from_user.id)
            if not session:
                await _edit_message(q, "Sesi konfirmasi tidak valid atau kedaluwarsa. Silakan pilih produk kembali.", _main_keyboard(), parse_mode=None)
                return
            await _checkout_listvip(q, context, int(session["product_id"]), parts[2], use_cashback=(action == "confirmcash"))
        elif action == "cancelconfirm" and len(parts) == 3:
            cancel_product_session(parts[2], q.from_user.id)
            context.user_data.pop("district_cart_mode", None)
            await show_shop_menu(update, context, True)
        elif action == "checkout":
            await _render_listvip(q, q.from_user.id, context)
        elif action == "back":
            await show_shop_menu(update, context, True)
        else:
            await _edit_message(q, "Aksi LIST VIP tidak valid.", _listvip_keyboard(_catalog_products(), get_cart_items(q.from_user.id, "listvip")), parse_mode=None)

    elif namespace == "bulk":
        await q.answer()
        if action == "toggle" and len(parts) == 3 and parts[2].isdigit():
            toggle_cart_item(q.from_user.id, "bulk", int(parts[2]))
            await _render_bulk(q, q.from_user.id, context)
        elif action == "clear":
            clear_cart(q.from_user.id, "bulk")
            context.user_data.pop("district_voucher", None)
            await _render_bulk(q, q.from_user.id, context)
        elif action == "checkout":
            await _checkout(q, context, "bulk")
        elif action == "back":
            await show_shop_menu(update, context, True)
        else:
            await _edit_message(q, "Aksi BORONG VIP tidak valid.", _bulk_keyboard(_catalog_products(), get_cart_items(q.from_user.id, "bulk")), parse_mode=None)


def _claim_delivery(order_ref):
    """Atomically claim a paid order so webhook and manual refresh cannot deliver twice."""
    with db.connection() as conn:
        changed = conn.execute(
            """UPDATE district_orders SET status='delivering',updated_at=CURRENT_TIMESTAMP
               WHERE order_ref=? AND status IN ('preparing','delivery_failed')
                 AND stock_released=0 AND EXISTS (
                     SELECT 1 FROM payment_orders p WHERE p.order_ref=district_orders.order_ref
                     AND p.trx_id=district_orders.payment_trx_id AND p.status='paid'
                     AND p.user_id=district_orders.user_id AND p.requested_amount=district_orders.total
                 )""",
            (str(order_ref),),
        ).rowcount
        if changed:
            _event(conn, order_ref, "delivering", "Sistem mengambil tugas pengiriman akses.")
        return bool(changed)


async def deliver_paid_order(application, order_ref):
    """Create unique one-member invite links with an atomic single-worker claim."""
    order = get_order(order_ref)
    if not order or order["status"] not in {"preparing", "delivery_failed"}:
        return
    try:
        import cashback
        await cashback.notify_order(application, order_ref)
    except Exception:
        logger.exception("Cashback notification dispatch failed for %s", order_ref)
    if not _claim_delivery(order_ref):
        logger.info("Delivery already claimed or order is not payable: %s", order_ref)
        return
    order = get_order(order_ref)
    links = []
    expires_at = int(time.time()) + INVITE_TTL
    sent = False
    try:
        for item in order["items"]:
            existing = item.get("delivery_links", "")
            qty_links = existing.splitlines() if existing else []
            while len(qty_links) < int(item["quantity"]):
                invite = await application.bot.create_chat_invite_link(
                    chat_id=item["chat_id"],
                    member_limit=1,
                    expire_date=expires_at,
                )
                qty_links.append(invite.invite_link)
                # Persist each link immediately so a retry never creates a second
                # invite for a link that was already generated before a failure.
                with db.connection() as conn:
                    conn.execute(
                        "UPDATE district_order_items SET delivery_links=? WHERE id=?",
                        ("\n".join(qty_links), item["id"]),
                    )
            links.extend(qty_links)
        import set_txt
        owner = db.get_user(order["user_id"]) or {}
        product_summary = ", ".join(item["product_name"] for item in order["items"])
        text = set_txt.render_text("paid", user=owner, bot=application.bot, context={
            "order_id": order_ref, "product_name": product_summary,
            "price": f"Rp{int(order['total']):,}", "status": "PAID",
        }) + "\n\n"
        text += "\n".join(f"{idx}. <code>{html.escape(link)}</code>" for idx, link in enumerate(links, 1))
        text += f"\n\nMasa berlaku link: {INVITE_TTL // 3600} jam. Setiap link hanya dapat digunakan satu akun."
        await application.bot.send_message(order["user_id"], text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        sent = True
        with db.connection() as conn:
            if not conn.execute("""UPDATE district_orders SET status='completed',
                    updated_at=CURRENT_TIMESTAMP,completed_at=CURRENT_TIMESTAMP
                    WHERE order_ref=? AND status='delivering'""", (order_ref,)).rowcount:
                return
            _event(conn, order_ref, "completed", "Invite link unik berhasil dibuat dan dikirim.")
            for item in order["items"]:
                conn.execute(
                    "UPDATE district_products SET sold_count=sold_count+? WHERE product_id=?",
                    (item["quantity"], item["product_id"]),
                )
    except Exception as exc:
        logger.exception("District auto-delivery failed for %s", order_ref)
        if sent or (isinstance(exc, NetworkError) and not isinstance(exc, BadRequest)):
            # Telegram may already have delivered the message. Never replay blindly.
            await _notify_admins(application, f"Periksa pengiriman {order_ref} sebelum retry. Status Telegram belum pasti.")
            return
        _set_order_status(order_ref, "delivery_failed", type(exc).__name__)
        await _notify_admins(application, f"⚠️ SIN DISTRICT delivery gagal untuk {order_ref}. Gunakan /district_retry {order_ref}.")
        await application.bot.send_message(order["user_id"], f"Pembayaran berhasil, tetapi pengiriman akses tertunda. Admin telah diberi tahu. Order: {order_ref}")

    else:
        try:
            _create_testimonial(order)
        except Exception:
            logger.exception("Local testimonial failed after delivery order=%s", order_ref)


def _create_testimonial(order):
    with db.connection() as conn:
        row = conn.execute("SELECT user_id FROM district_orders WHERE order_ref=?", (order["order_ref"],)).fetchone()
        user = db.get_user(row["user_id"]) if row else {}
        summary = ", ".join(f"{i['product_name']} × {i['quantity']}" for i in order["items"])
        conn.execute(
            """INSERT OR IGNORE INTO district_testimonials(order_ref,user_id,username,buyer_name,product_summary,quantity)
               VALUES(?,?,?,?,?,?)""",
            (order["order_ref"], row["user_id"], (user or {}).get("username"), (user or {}).get("first_name"), summary, sum(i["quantity"] for i in order["items"])),
        )


async def _notify_admins(application, message):
    import bot
    for admin_id in bot.ADMIN_IDS:
        try:
            await application.bot.send_message(admin_id, message)
        except TelegramError:
            logger.warning("Could not notify district admin %s", admin_id)


async def retry_delivery(update, context):
    import bot
    if not bot.is_admin(update):
        return
    if not context.args:
        await update.effective_message.reply_text("Format: /district_retry <ORDER_REF>")
        return
    order = get_order(context.args[0])
    if not order:
        await update.effective_message.reply_text("Order tidak ditemukan.")
        return
    if order["status"] == "delivering":
        try:
            started = datetime.strptime(order["updated_at"], "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            await update.effective_message.reply_text("Status pengiriman belum dapat dipastikan. Periksa log terlebih dahulu.")
            return
        if (datetime.now(timezone.utc).replace(tzinfo=None) - started).total_seconds() < 600:
            await update.effective_message.reply_text("Order masih tercatat sedang diproses. Tunggu 10 menit sebelum retry untuk mencegah pengiriman ganda.")
            return
        with db.connection() as conn:
            changed = conn.execute("""UPDATE district_orders SET status='delivery_failed',updated_at=CURRENT_TIMESTAMP
                WHERE order_ref=? AND status='delivering' AND updated_at=?""",
                (order["order_ref"], order["updated_at"])).rowcount
            if changed:
                _event(conn, order["order_ref"], "delivery_failed", "Admin membuka ulang proses yang macet.")
        if not changed:
            await update.effective_message.reply_text("Status sudah berubah. Periksa ulang order.")
            return
    elif order["status"] not in {"delivery_failed", "preparing"}:
        await update.effective_message.reply_text("Order tidak berada pada status yang dapat dikirim ulang.")
        return
    await deliver_paid_order(context.application, order["order_ref"])
    latest = get_order(order["order_ref"])
    await update.effective_message.reply_text(f"Retry diproses. Status sekarang: {latest['status']}.")


async def admin_addproduct(update, context):
    import bot
    if not bot.is_admin(update):
        return
    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|", 3)]
    if len(parts) != 4:
        await update.effective_message.reply_text(
            "Format: /district_addproduct HARGA | CHAT_ID | NAMA | DESKRIPSI\n"
            "Contoh: /district_addproduct 50000 | -100123456789 | VIP INDO | Akses komunitas digital"
        )
        return
    try:
        price = int(parts[0])
        chat = await context.bot.get_chat(parts[1])
        member = await context.bot.get_chat_member(chat.id, context.bot.id)
        if getattr(member, "status", None) not in {"administrator", "creator"}:
            raise ValueError("Bot harus menjadi admin pada channel/grup tujuan.")
        if getattr(member, "status", None) != "creator" and not getattr(member, "can_invite_users", False):
            raise ValueError("Bot harus memiliki izin membuat invite link.")
        pid = add_product(parts[2], parts[3], price, str(chat.id))
        await update.effective_message.reply_text(f"Produk #{pid} berhasil ditambahkan. Akses bot ke tujuan sudah diverifikasi.")
    except Exception as exc:
        logger.exception("District product creation failed")
        await update.effective_message.reply_text(f"Gagal menambahkan produk: {html.escape(str(exc))}")


async def admin_products(update, context):
    import bot
    if not bot.is_admin(update):
        return
    rows = list_products(False)
    await update.effective_message.reply_text(
        "\n".join(f"#{p['product_id']} | {p['name']} | Rp{p['price']:,} | stok {p['stock']} | {'aktif' if p['active'] else 'nonaktif'}" for p in rows) or "Belum ada produk."
    )


async def admin_stock(update, context):
    import bot
    if not bot.is_admin(update):
        return
    if (len(context.args) != 2 or not context.args[0].isdigit()
            or not context.args[1].lstrip("-").isdigit() or int(context.args[1]) < -1):
        await update.effective_message.reply_text("Format: /district_stock <PRODUCT_ID> <STOK|-1>")
        return
    ok = set_stock(int(context.args[0]), int(context.args[1]))
    await update.effective_message.reply_text("Stok diperbarui." if ok else "Produk tidak ditemukan.")


async def admin_orders(update, context):
    import bot
    if not bot.is_admin(update):
        return
    rows = list_recent_orders()
    await update.effective_message.reply_text(
        "\n".join(f"{r['order_ref']} | {r['user_id']} | Rp{r['total']:,} | {r['status']}" for r in rows) or "Belum ada order."
    )


async def admin_order(update, context):
    import bot
    if not bot.is_admin(update):
        return
    if not context.args:
        await update.effective_message.reply_text("Format: /district_order <ORDER_REF>")
        return
    order = get_order(context.args[0])
    await update.effective_message.reply_text(format_order(order), parse_mode=ParseMode.HTML) if order else await update.effective_message.reply_text("Order tidak ditemukan.")


async def voucher_command(update, context):
    import bot
    if not bot.is_admin(update):
        return
    if len(context.args) not in {3, 4}:
        await update.effective_message.reply_text("Format: /district_voucher CODE percent|fixed VALUE [MIN_TOTAL]")
        return
    try:
        create_voucher(context.args[0], context.args[1].lower(), int(context.args[2]), int(context.args[3]) if len(context.args) == 4 else 0)
        await update.effective_message.reply_text("Voucher berhasil dibuat.")
    except Exception as exc:
        await update.effective_message.reply_text(f"Gagal: {html.escape(str(exc))}")


async def use_voucher(update, context):
    code = " ".join(context.args).strip().upper()
    if not code:
        await update.effective_message.reply_text("Format: /voucher <KODE>")
        return
    mode = context.user_data.get("district_cart_mode", "bulk")
    cart = get_cart_items(update.effective_user.id, mode)
    if not cart:
        other_mode = "listvip" if mode == "bulk" else "bulk"
        cart = get_cart_items(update.effective_user.id, other_mode)
        mode = other_mode
    if not cart:
        await update.effective_message.reply_text("Pilih produk di LIST VIP atau BORONG VIP terlebih dahulu.")
        return
    context.user_data["district_cart_mode"] = mode
    try:
        with db.connection() as conn:
            subtotal = sum((get_product(pid) or {}).get("price", 0) * qty for pid, qty in cart.items())
            discount, _ = _voucher_discount(conn, code, subtotal)
        context.user_data["district_voucher"] = code
        await update.effective_message.reply_text(f"Voucher {code} diterapkan. Diskon Rp{discount:,}. Lanjutkan ke keranjang untuk checkout.")
    except ValueError as exc:
        await update.effective_message.reply_text(str(exc))


def format_testimonial(order_ref):
    with db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM district_testimonials WHERE order_ref=?", (str(order_ref),)
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    buyer_id = str(item["user_id"])
    masked_id = ("*" * max(0, len(buyer_id) - 4)) + buyer_id[-4:]
    import set_txt
    user = db.get_user(item["user_id"]) or {}
    template = set_txt.render_text("testi", user=user, context={
        "order_id": item["order_ref"], "product_name": item["product_summary"],
        "price": "Tidak tersedia", "status": "COMPLETED",
    })
    return (
        template + "\n\n"
        "<b>🔔 TESTIMONI TRANSAKSI — SIN DISTRICT</b>\n"
        f"Tanggal: {html.escape(item['created_at'])}\n"
        f"Buyer: {html.escape(item['buyer_name'] or 'Customer')}\n"
        f"ID Buyer: <code>{masked_id}</code>\n"
        f"Username: @{html.escape(item['username'] or '-')}\n"
        f"VIP: {html.escape(item['product_summary'])}\n"
        f"Jumlah: {item['quantity']}\n"
        f"UUID Order: <code>{html.escape(item['order_ref'])}</code>"
    )


async def admin_testimonial(update, context):
    import bot
    if not bot.is_admin(update):
        return
    if not context.args:
        await update.effective_message.reply_text("Format: /district_testimonial <ORDER_REF>")
        return
    result = format_testimonial(context.args[0])
    if not result:
        await update.effective_message.reply_text("Testimoni belum tersedia. Order harus selesai terlebih dahulu.")
        return
    await update.effective_message.reply_text(result, parse_mode=ParseMode.HTML)


async def history_command(update, context):
    rows = list_user_orders(update.effective_user.id)
    if not rows:
        await update.effective_message.reply_text("Belum ada riwayat order.")
        return
    from keyboard_layout import build_single_column_keyboard
    order_buttons = [_button(f"{r['order_ref']} | Rp{r['total']:,} | {r['status']}", f"district:track:{r['order_ref']}", "primary") for r in rows]
    kb = build_single_column_keyboard(order_buttons + [_button("KEMBALI", "district:menu", "danger")])
    await update.effective_message.reply_text("Pilih pesanan:", reply_markup=kb)


def register(app):
    init_db()
    app.add_handler(CommandHandler("district", start))
    app.add_handler(CommandHandler("order", history_command))
    app.add_handler(CommandHandler("voucher", use_voucher))
    app.add_handler(CommandHandler("district_addproduct", admin_addproduct))
    app.add_handler(CommandHandler("district_products", admin_products))
    app.add_handler(CommandHandler("district_stock", admin_stock))
    app.add_handler(CommandHandler("district_orders", admin_orders))
    app.add_handler(CommandHandler("district_order", admin_order))
    app.add_handler(CommandHandler("district_voucher", voucher_command))
    app.add_handler(CommandHandler("district_retry", retry_delivery))
    app.add_handler(CommandHandler("district_testimonial", admin_testimonial))
    from payment import testimonials
    testimonials.register(app)
    app.add_handler(CallbackQueryHandler(callback, pattern=r"^(?:district|listvip|bulk):"))