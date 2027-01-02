"""Bounded runtime services for the single polling process."""
import asyncio
import json
import logging
import os
import time
from collections import OrderedDict
from urllib.parse import quote

from telegram import Update
from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError
from telegram.ext import ApplicationHandlerStop

import sin_fileshare_db as db

log = logging.getLogger(__name__)
_windows = OrderedDict()


class SafeFormatter(logging.Formatter):
    def format(self, record):
        message = super().format(record)
        for key in ("BOT_TOKEN", "KIPAY_API_KEY", "KIPAY_WEBHOOK_SECRET"):
            secret = os.getenv(key, "").strip()
            if secret:
                message = message.replace(secret, "***").replace(quote(secret, safe=""), "***")
        return json.dumps({"time": self.formatTime(record), "level": record.levelname,
                           "logger": record.name, "message": message}, ensure_ascii=False)


def configure_logging():
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter("%(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)


async def guard(update: Update, context):
    """Reject owner mismatches and bursts before running business handlers."""
    user, chat, query = update.effective_user, update.effective_chat, update.callback_query
    if not user or not chat or chat.id != user.id:
        if query:
            await query.answer("Gunakan menu di chat pribadi bot.", show_alert=True)
        raise ApplicationHandlerStop
    # Abandon a customer draft before entering a different input workflow.
    message = getattr(update, "effective_message", None)
    if (
        query
        and not str(query.data).startswith(
            (
                "hub:report:",
                "hub:send:",
                "hub:stop:",
                "hub:s:listvip:search",
                "hub:s:bulk:search",
                "hub:s:listvip:voucher",
                "hub:s:bulk:voucher",
            )
        )
    ) or (
        not query
        and message
        and (getattr(message, "text", None) or "").startswith("/")
        and message.text.split()[0].split("@")[0] != "/cancel"
    ):
        import sin_support

        sin_support.clear(update)
    now = time.monotonic()
    start, hits = _windows.pop(user.id, (now, 0))
    if now - start >= 5:
        start, hits = now, 0
    _windows[user.id] = (start, hits + 1)
    if len(_windows) > 4096:
        _windows.popitem(last=False)
    if hits >= 12:
        if query and hits == 12:
            await query.answer("Tunggu sebentar sebelum mencoba lagi.")
        raise ApplicationHandlerStop

    if context.user_data.get("share_input") and message and not query and message.text:
        if message.text.startswith("/") and message.text.split()[0].split("@")[0] in {
            "/cancel",
            "/start",
            "/resume",
        }:
            context.user_data.pop("share_input")
            if message.text.split()[0].split("@")[0] == "/cancel":
                await message.reply_text("Input password dibatalkan.")
                raise ApplicationHandlerStop
        else:
            from share_commands import password

            await password(update, context)

    if context.user_data.get("store_input"):
        if query or (message and (message.text or "").startswith("/")):
            context.user_data.pop("store_input")
            if not query and message.text.split()[0].split("@")[0] == "/cancel":
                await message.reply_text("Input toko dibatalkan.")
                raise ApplicationHandlerStop
        elif message and message.text:
            import district_ui

            await district_ui.receive(update, context)
            raise ApplicationHandlerStop


async def on_error(update, context):
    log.error("Handler failed update_id=%s", getattr(update, "update_id", None),
              exc_info=context.error)


def schedule(chat_id, message_id, delay):
    with db.connection() as conn:
        schedule_delivery(conn, chat_id, message_id, delay)


def schedule_delivery(conn, chat_id, message_id, delay):
    if chat_id > 0 and message_id > 0:
        conn.execute("""INSERT OR IGNORE INTO pending_deletions(chat_id,message_id,due,delivery)
                        VALUES(?,?,?,1)""", (chat_id, message_id, int(time.time()) + max(0, delay)))


def _due():
    with db.connection() as conn:
        return conn.execute("""SELECT * FROM pending_deletions p WHERE delivery=1 AND chat_id>0
             AND due<=? AND EXISTS (SELECT 1 FROM delivery_events e WHERE e.user_id=p.chat_id
             AND e.message_id=p.message_id AND e.state='DELIVERED')
             ORDER BY due LIMIT 25""", (int(time.time()),)).fetchall()


async def delete_due(bot):
    rows = await asyncio.to_thread(_due)
    for row in rows:
        import sin_district
        from sin_hub import invoice_message
        pair = row["chat_id"], row["message_id"]
        retry = None
        try:
            if not sin_district.is_menu_message(*pair) and not invoice_message(*pair):
                await bot.delete_message(chat_id=pair[0], message_id=pair[1])
        except RetryAfter as exc:
            delay = exc.retry_after
            retry = int(delay.total_seconds() if hasattr(delay, "total_seconds") else delay) + 1
        except BadRequest:
            log.warning("Message missing or cannot be deleted chat=%s message=%s", *pair)
        except NetworkError:
            retry = 30
        except TelegramError:
            log.warning("Cannot delete chat=%s message=%s", *pair)
        with db.connection() as conn:
            if retry and row["attempts"] < 3:
                conn.execute("""UPDATE pending_deletions SET due=?, attempts=attempts+1
                                WHERE chat_id=? AND message_id=?""", (int(time.time()) + retry, *pair))
            else:
                if retry:
                    log.warning("Delete retries exhausted chat=%s message=%s", *pair)
                conn.execute("DELETE FROM pending_deletions WHERE chat_id=? AND message_id=?", pair)


async def cleanup_loop(bot):
    while True:
        try:
            from share_commands import expire_drafts
            expire_drafts()
            await delete_due(bot)
        except Exception:
            log.exception("Cleanup cycle failed")
        await asyncio.sleep(2)
