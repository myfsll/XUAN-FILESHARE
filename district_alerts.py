"""Single opt-in restock worker. Never replay an ambiguous Telegram delivery."""

import asyncio
import html
import set_txt
import logging
import time
from aiohttp import ClientError
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

import district_store as store
import sin_fileshare_db as db
from keyboard_layout import action, build_keyboard
from sin_ui import rupiah

log = logging.getLogger(__name__)


def recover():
    with db.connection() as c:
        c.execute("UPDATE district_alerts SET state='unknown' WHERE state='sending'")


def take(now):
    with db.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute(
            """SELECT a.* FROM district_alerts a
            JOIN district_products p USING(product_id) LEFT JOIN users u USING(user_id)
            WHERE a.state='pending' AND a.due<=? AND p.active AND p.visible AND p.stock!=0
              AND coalesce(u.is_banned,0)=0 AND NOT EXISTS
                (SELECT 1 FROM settings WHERE key='maintenance' AND value='ON')
            ORDER BY a.due,a.rowid LIMIT 1""",
            (now,),
        ).fetchone()
        if not r:
            return
        item = store.products(c, r["user_id"], {r["product_id"]: 1})[0]
        c.execute(
            """UPDATE district_alerts SET state='sending',tries=tries+1
                   WHERE user_id=? AND product_id=?""",
            (r["user_id"], r["product_id"]),
        )
        return r["user_id"], r["product_id"], r["tries"] + 1, item["name"], item["price"]


def finish(uid, pid, state, due):
    with db.connection() as c:
        c.execute(
            """UPDATE district_alerts SET state=?,due=?
                     WHERE user_id=? AND product_id=? AND state='sending'""",
            (state, due, uid, pid),
        )


async def notify_one(api):
    item = await asyncio.to_thread(take, int(time.time()))
    if not item:
        return 15
    uid, pid, tries, name, price = item
    state, wait = "sent", 1
    markup = build_keyboard(
        [
            [action("Lihat produk", f"hub:item:0:{pid}", "success")],
            [action("Berhenti berlangganan", f"hub:s:listvip:watch:0:{pid}:0")],
        ]
    )
    try:
        await set_txt.send_template_message(
            api,
            uid,
            "restock",
            db.get_user(uid) or {"user_id": uid},
            dict(product_name=name, price=rupiah(price), status="Tersedia"),
            markup,
            banner_key="restock",
            extra=f"\n\n{html.escape(name)} tersedia kembali · {rupiah(price)}",
        )
    except RetryAfter as exc:
        seconds = exc.retry_after
        wait = int(seconds.total_seconds() if hasattr(seconds, "total_seconds") else seconds) + 1
        state = "pending" if tries < 3 else "failed"
    except (Forbidden, BadRequest):
        state = "failed"
    except (TelegramError, RuntimeError, TimeoutError, ClientError):
        state = "unknown"
    await asyncio.to_thread(finish, uid, pid, state, int(time.time()) + wait)
    return wait


async def worker(api):
    await asyncio.to_thread(recover)
    while True:
        try:
            delay = await notify_one(api)
        except Exception:
            log.exception("Restock notification cycle failed")
            delay = 30
        await asyncio.sleep(delay)
