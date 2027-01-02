"""SQLite persistence for payment transactions, sharing SIN's existing database."""
from contextlib import nullcontext
import sqlite3

from sin_fileshare_db import connection


def init_payment_db():
    with connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS payment_orders (
            order_ref TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            requested_amount INTEGER NOT NULL,
            unique_code INTEGER NOT NULL DEFAULT 0,
            amount INTEGER NOT NULL,
            fee_amount INTEGER,
            fee_bearer TEXT,
            net_amount INTEGER,
            trx_id TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'pending',
            provider TEXT,
            expires_at TEXT,
            qr_payload TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            paid_at TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS payment_webhook_deliveries (
            delivery_id TEXT PRIMARY KEY,
            event TEXT NOT NULL,
            trx_id TEXT,
            received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")


def create_payment_order(order_ref, user_id, requested_amount, gateway_response, *, conn=None):
    with (connection() if conn is None else nullcontext(conn)) as conn:
        conn.execute(
            """INSERT INTO payment_orders(
                order_ref,user_id,requested_amount,unique_code,amount,fee_amount,
                fee_bearer,net_amount,trx_id,status,provider,expires_at,qr_payload
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                str(order_ref), int(user_id), int(requested_amount),
                int(gateway_response.get("unique_code") or 0),
                int(gateway_response["amount"]),
                gateway_response.get("fee_amount"),
                gateway_response.get("fee_bearer"),
                gateway_response.get("net_amount"),
                str(gateway_response["trx_id"]),
                str(gateway_response.get("status") or "pending").lower(),
                gateway_response.get("provider"),
                gateway_response.get("expires_at"),
                gateway_response.get("qr_payload"),
            ),
        )


def get_payment_by_trx(trx_id):
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM payment_orders WHERE trx_id=?", (str(trx_id),)
        ).fetchone()
        return dict(row) if row else None


def get_payment_by_ref(order_ref):
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM payment_orders WHERE order_ref=?", (str(order_ref),)
        ).fetchone()
        return dict(row) if row else None


def update_payment_status(trx_id, gateway_data, delivery_id=None):
    """Apply a verified gateway status once; paid is terminal and never downgraded."""
    status = str(gateway_data.get("status") or "").lower()
    if status not in {"pending", "paid", "expired", "failed", "cancelled", "unpaid"}:
        return False
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute(
            "SELECT * FROM payment_orders WHERE trx_id=?", (str(trx_id),)
        ).fetchone()
        if not order:
            return False
        if delivery_id:
            try:
                conn.execute(
                    "INSERT INTO payment_webhook_deliveries(delivery_id,event,trx_id) VALUES(?,?,?)",
                    (str(delivery_id), str(gateway_data.get("event") or "status.sync"), str(trx_id)),
                )
            except sqlite3.IntegrityError:
                return False
        current = str(order["status"]).lower()
        if current == "paid":
            return False
        if current in {"expired", "failed", "cancelled"} and status != "paid":
            return False
        conn.execute(
            """UPDATE payment_orders SET status=?,
               provider=COALESCE(?,provider),
               fee_amount=COALESCE(?,fee_amount),
               fee_bearer=COALESCE(?,fee_bearer),
               net_amount=COALESCE(?,net_amount),
               updated_at=CURRENT_TIMESTAMP,
               paid_at=CASE WHEN ?='paid' THEN CURRENT_TIMESTAMP ELSE paid_at END
               WHERE trx_id=?""",
            (
                status, gateway_data.get("provider"), gateway_data.get("fee_amount"),
                gateway_data.get("fee_bearer"), gateway_data.get("net_amount"),
                status, str(trx_id),
            ),
        )
        return current != status


def list_recent_payments(limit=10):
    with connection() as conn:
        return [
            dict(row) for row in conn.execute(
                "SELECT * FROM payment_orders ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        ]


def matches_invoice(payment, latest):
    """Compare integer rupiah without rounding fractional amounts."""
    if not isinstance(latest, dict):
        return False
    amount = latest.get("amount")
    return (type(amount) in (int, str)
            and str(amount) == str(payment["amount"])
            and str(latest.get("trx_id") or "") == str(payment["trx_id"])
            and latest.get("note") == payment["order_ref"])
