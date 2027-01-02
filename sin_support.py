"""Private customer reports. A draft contains plain text and IDs only."""
import asyncio
import html
import secrets
import time
from collections import OrderedDict

from telegram import InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop

import sin_fileshare_db as db
from keyboard_layout import action, navigation
from sin_ui import EXPIRED, DENIED, full_name, timestamp

CATEGORIES = {"pay": "💳 Kendala pembayaran", "vip": "👑 Kendala VIP",
              "order": "📦 Kendala pesanan", "file": "📁 Kendala File Share",
              "bug": "🐞 Laporkan bug"}
_drafts = OrderedDict()


def _key(update):
    return update.effective_user.id, update.effective_chat.id


def clear(update):
    _drafts.pop(_key(update), None)


def current(update):
    while _drafts and next(iter(_drafts.values()))["until"] <= time.monotonic():
        _drafts.popitem(last=False)
    return _drafts.get(_key(update))


def begin(update, category):
    draft = current(update)
    if draft and draft["category"] == category:
        return draft
    clear(update)
    if len(_drafts) >= 256:
        _drafts.popitem(last=False)
    draft = {"category": category, "token": secrets.token_hex(8), "until": time.monotonic() + 600}
    _drafts[_key(update)] = draft
    return draft


def prompt(draft):
    text = f"<b>{CATEGORIES[draft['category']]}</b>\n\n"
    rows = []
    if "body" in draft:
        text += html.escape(draft["body"]) + "\n\nKirim laporan ini ke admin?"
        rows.append([action("✅ Kirim laporan", "hub:send:" + draft["token"], "success")])
    else:
        text += ("Jelaskan kendala dalam satu pesan teks, maksimal 1.000 karakter. "
                 "Sertakan ID pesanan bila ada. Jangan kirim PIN, token atau kata sandi.")
    rows.append([action("❌ Batal", "hub:stop:" + draft["token"], "danger")])
    return text, InlineKeyboardMarkup(rows)


async def receive(update, context):
    draft = current(update)
    if not draft or "body" in draft:
        return
    user = update.effective_user
    import bot
    if (user.id != update.effective_chat.id or (db.get_user(user.id) or {}).get("is_banned")
            or (db.get_setting("maintenance", "OFF") == "ON" and not bot.is_admin(update))):
        clear(update)
        raise ApplicationHandlerStop
    message = update.effective_message
    body = (message.text or "").strip()
    if not 1 <= len(body) <= 1000:
        await message.reply_text("Kirim 1–1.000 karakter atau tekan Batal pada menu bantuan.")
    else:
        draft.update(body=body, source=message.message_id)
        text, keyboard = prompt(draft)
        await message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)
    raise ApplicationHandlerStop


def _save(user, draft):
    with db.connection() as conn:
        cur = conn.execute("""INSERT INTO hub_reports(user_id,username,full_name,category,body,source_message_id)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,source_message_id) DO NOTHING""",
                   (user.id, getattr(user, "username", None), full_name(user),
                    draft["category"], draft["body"], draft["source"]))
        if cur.rowcount:
            return cur.lastrowid


def _format(row):
    name = html.escape(row["full_name"])
    handle = "@" + html.escape(row["username"]) if row["username"] else "-"
    return (f"<b>#{row['id']} · {CATEGORIES[row['category']]}</b>\n"
            f"{name} · {handle} · <code>{row['user_id']}</code>\n"
            f"{timestamp(row['created_at'])}\n\n{html.escape(row['body'])}")


def _lookup(report_id=None, offset=0):
    with db.connection() as conn:
        if report_id is not None:
            return conn.execute("SELECT * FROM hub_reports WHERE id=?", (report_id,)).fetchone()
        return conn.execute("SELECT * FROM hub_reports ORDER BY id DESC LIMIT 1 OFFSET ?", (offset,)).fetchone()


async def submit(update, context, token):
    import bot
    draft = current(update)
    if not draft or token != draft["token"] or "body" not in draft:
        return EXPIRED
    report_id = await asyncio.to_thread(_save, update.effective_user, draft)
    clear(update)
    if not report_id:
        return "Laporan ini sudah tercatat."
    text = _format(_lookup(report_id))
    sent = 0
    for admin in bot.ADMIN_IDS:
        try:
            await context.bot.send_message(admin, text, parse_mode="HTML", disable_web_page_preview=True)
            sent += 1
        except TelegramError:
            continue
    with db.connection() as conn:
        conn.execute("UPDATE hub_reports SET notified=? WHERE id=?", (sent, report_id))
    result = "terkirim ke admin" if sent else "tersimpan. Notifikasi admin belum terkirim"
    return f"✅ Laporan <code>#{report_id}</code> {result}."


async def reports(update, context):
    import bot
    q = update.callback_query
    if not bot.is_admin(update) or update.effective_user.id != update.effective_chat.id:
        if q:
            await q.answer(DENIED, show_alert=True)
        else:
            await update.effective_message.reply_text(DENIED)
        return
    if q:
        from sin_hub import answer
        if not await answer(q):
            return
    offset = int(q.data.split(":")[-1]) if q else 0
    row = _lookup(offset=offset)
    text = "Belum ada laporan." if not row else _format(row) + f"\n\nAdmin menerima notifikasi: {row['notified']}"
    buttons = []
    if offset:
        buttons.append(action("⬅️ Sebelumnya", f"reports:{offset-1}"))
    if row and _lookup(offset=offset+1):
        buttons.append(action("➡️ Selanjutnya", f"reports:{offset+1}"))
    rows = ([buttons] if buttons else []) + navigation()
    send = q.message.edit_text if q else update.effective_message.reply_text
    try:
        await send(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows), disable_web_page_preview=True)
    except TelegramError as exc:
        if "message is not modified" not in str(exc).lower():
            raise
