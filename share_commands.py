"""Private FileShare controls. Passwords never enter callback data or persisted drafts."""
import asyncio
import hashlib
import hmac
import re
import secrets
from contextlib import suppress
from collections import OrderedDict
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler

import bot
from keyboard_layout import action, build_keyboard
import share_delivery
import share_store as store
import sin_fileshare_db as db

DURATIONS = {"10m":600, "30m":1800, "1h":3600, "6h":21600, "12h":43200, "24h":86400,
             "1d":86400, "3d":259200, "7d":604800, "30d":2592000, "permanent":None}
CONTROLS = ("linkinfo", "setexpire", "setlimit", "setpassword", "removepassword", "revoke", "restore")
REPORTS = ("filestats", "topfiles", "storageinfo", "ownerfiles", "deliveries")
PENDING = ("pending_file_code", "pending_batch_token", "pending_resume")
_hash_slots = asyncio.Semaphore(2)
_drafts = OrderedDict()


def expire_drafts():
    while _drafts and next(iter(_drafts.values()))[0] <= store.now():
        _, (_, data) = _drafts.popitem(last=False)
        data.pop("share_input", None)
        data.pop("share_confirm", None)


def remember(context, key, draft):
    expire_drafts()
    data = context.user_data
    if id(data) not in _drafts and len(_drafts) >= 512:
        raise store.Denied("Sesi verifikasi sedang penuh. Coba lagi nanti.")
    _drafts.pop(id(data), None)
    data[key] = draft
    _drafts[id(data)] = (store.now()+300, data)


def private(update):
    uid = update.effective_user.id
    if uid != update.effective_chat.id or (db.get_user(uid) or {}).get("is_banned"):
        raise store.Denied(store.DENIED)
    if db.get_setting("maintenance") == "ON" and not bot.is_admin(update):
        raise store.Denied("Bot sedang maintenance.")
    return uid


def clear(context):
    _drafts.pop(id(context.user_data), None)
    for key in (*PENDING, "share_input", "share_confirm"):
        context.user_data.pop(key, None)


def pending(context, token, sid=None):
    clear(context)
    context.user_data["pending_batch_token" if token.startswith("b_") else "pending_file_code"] = token
    if sid:
        context.user_data["pending_resume"] = sid


def validate(link, uid, sid):
    with db.connection() as c:
        store.check(c, link["code"], uid, link["revision"], bot.CHANNEL_ID, sid)


async def proceed(update, context):
    token = context.user_data.get("pending_file_code") or context.user_data.get("pending_batch_token")
    if not token:
        return False
    sid = context.user_data.get("pending_resume")
    clear(context)
    msg = update.effective_message
    try:
        uid = private(update)
        link = await asyncio.to_thread(store.resolve, token, bot.CHANNEL_ID)
        await asyncio.to_thread(validate, link, uid, sid)
        request = str(getattr(msg, "message_id", None) or secrets.token_hex(12))
        if link["digest"]:
            cooldown(uid, link["code"])
            remember(context, "share_input", (uid, store.now()+300, link["code"], link["revision"], request, sid))
            await msg.reply_text("🔐 Kirim password tautan dalam 5 menit. Gunakan /cancel untuk membatalkan.")
        else:
            await share_delivery.launch(context, uid, link["code"], request, link["revision"], sid)
    except store.Denied as exc:
        await msg.reply_text(str(exc))
    return True


def cooldown(uid, code):
    with db.connection() as c:
        c.execute("DELETE FROM share_failures WHERE rowid IN (SELECT rowid FROM share_failures WHERE at<=? LIMIT 100)",
                  (store.now()-600,))
        count = c.execute("SELECT COUNT(*) FROM share_failures WHERE uid=? AND code=? AND at>?",
                          (uid, code, store.now()-600)).fetchone()[0]
    if count >= 5:
        raise store.Denied("Terlalu banyak percobaan. Coba lagi dalam 10 menit.")


async def derive(text, salt):
    async with _hash_slots:
        return await asyncio.to_thread(hashlib.scrypt, text.encode(), salt=salt, n=2**15, r=8, p=3,
                                       maxmem=64*1024*1024, dklen=32)


async def password(update, context):
    draft = context.user_data.pop("share_input", None)
    if not draft:
        return
    msg = update.effective_message
    owner, deadline, code, rev, request, sid = draft
    try:
        with suppress(TelegramError):
            await msg.delete()
        uid = private(update)
        if uid != owner or deadline <= store.now():
            raise store.Denied("Sesi berakhir. Buka tautan atau perintah lagi.")
        link = store.resolve(code, bot.CHANNEL_ID)
        if link["revision"] != rev:
            raise store.Denied(store.STALE)
        if request is None:
            store.authorize(link, uid)
            if not 8 <= len(msg.text.strip()) <= 128 or len(msg.text) > 128:
                raise store.Denied("Gunakan 8–128 karakter. Ulangi /setpassword.")
            salt = secrets.token_bytes(16)
            value = (salt, await derive(msg.text, salt))
            await confirm_prompt(update, context, link, "setpassword", value)
        else:
            cooldown(uid, code)
            digest = await derive(msg.text, link["salt"])
            if not hmac.compare_digest(digest, link["digest"]):
                with db.connection() as c:
                    c.execute("INSERT INTO share_failures VALUES(?,?,?)", (code, uid, store.now()))
                    if c.execute("""SELECT COUNT(*) FROM share_failures
                                  WHERE uid=? AND code=? AND at>?""", (uid, code, store.now()-600)).fetchone()[0] >= 5:
                        c.execute("UPDATE share_failures SET at=? WHERE uid=? AND code=? AND at>?",
                                  (store.now(),uid,code,store.now()-600))
                cooldown(uid, code)
                context.user_data["share_input"] = draft
                raise store.Denied("Password salah. Silakan ulangi atau /cancel.")
            if await bot.subscription_gate(update, context):
                await share_delivery.launch(context, uid, code, request, rev, sid)
            else:
                pending(context, code, sid)
    except store.Denied as exc:
        await msg.reply_text(str(exc))
    except Exception:
        await msg.reply_text("Verifikasi gagal. Silakan mulai lagi.")
    if "share_input" not in context.user_data and "share_confirm" not in context.user_data:
        _drafts.pop(id(context.user_data), None)
    raise ApplicationHandlerStop


def wib(epoch):
    return datetime.fromtimestamp(epoch, ZoneInfo("Asia/Jakarta")).strftime("%d/%m/%Y %H.%M WIB")


def info(link):
    code = link["code"]
    file = db.get_file(code) or {}
    batch = db.get_batch_by_token(code) if link["kind"] == "batch" else None
    size = file.get("file_size")
    if batch:
        size = sum(f["file_size"] or 0 for f in batch["files"])
    status = "Aktif"
    if link["revoked"] or (link["kind"] == "batch" and not batch):
        status = "Nonaktif"
    elif link["expires"] and link["expires"] <= store.now():
        status = "Kedaluwarsa"
    elif link["cap"] and link["hits"] >= link["cap"]:
        status = "Kuota habis"
    created = datetime.fromisoformat(link["created"]).replace(tzinfo=ZoneInfo("UTC"))
    return (f"🔗 INFORMASI TAUTAN\n{code} · {status}\nPemilik · {link['owner'] or '-'}"
            f"\nJenis · {file.get('file_type', link['kind'])} · {file.get('file_name') or '-'}"
            f"\nUkuran metadata · {size or '-'} byte\nDibuat · {wib(created.timestamp())}"
            f"\nKedaluwarsa · {wib(link['expires']) if link['expires'] else 'Permanen'}"
            f"\nAkses berhasil · {link['hits']} / {link['cap'] or 'Tanpa batas'}"
            f"\nTerakhir · {wib(link['last_hit']) if link['last_hit'] else '-'}"
            f"\nPassword · {'Aktif' if link['digest'] else 'Tidak aktif'}")


async def confirm_prompt(update, context, link, command, value):
    nonce = secrets.token_urlsafe(12)
    remember(context, "share_confirm", (nonce, update.effective_user.id, store.now()+300,
                                        link["code"], link["revision"], command, value))
    kb = build_keyboard([[action("Konfirmasi", "share:y:"+nonce), action("Batal", "share:n:"+nonce)]])
    arg = context.args[-1] if command in ("setlimit","setexpire") else ""
    await update.effective_message.reply_text(f"Terapkan /{command} {arg} pada {link['code']}?", reply_markup=kb)


async def confirm(update, context):
    q = update.callback_query
    draft = context.user_data.get("share_confirm")
    try:
        uid = private(update)
        if (not draft or q.from_user.id != uid or q.message.chat_id != uid or draft[1] != uid
                or draft[2] <= store.now() or draft[0] != q.data.split(":")[-1]):
            raise store.Denied("Sesi tidak valid atau sudah berakhir.")
        context.user_data.pop("share_confirm")
        _drafts.pop(id(context.user_data), None)
        if q.data.startswith("share:y:"):
            _, _, _, code, rev, cmd, value = draft
            await asyncio.to_thread(store.change, code, uid, rev, cmd, value)
            text = "✅ Tautan diperbarui."
        else:
            text = "Dibatalkan."
    except store.Denied as exc:
        return await q.answer(str(exc), show_alert=True)
    await q.answer()
    await q.edit_message_text(text)


async def command(update, context):
    msg, args = update.effective_message, context.args
    cmd = msg.text.split()[0][1:].split("@")[0].lower()
    clear(context)
    try:
        uid = private(update)
        if cmd in REPORTS:
            if not bot.is_admin(update):
                raise store.Denied(store.DENIED)
            return await msg.reply_text(await asyncio.to_thread(report, cmd, args))
        if cmd == "resume" and not args:
            with db.connection() as c:
                sessions = c.execute("""SELECT sid FROM share_sessions s WHERE uid=? AND EXISTS
                    (SELECT 1 FROM delivery_events e WHERE e.sid=s.sid AND
                     e.state IN ('PENDING','RETRY_PENDING','FAILED') AND attempts<3)
                    ORDER BY created DESC LIMIT 5""", (uid,)).fetchall()
            return await msg.reply_text("\n".join("/resume " + r[0] for r in sessions)
                                        or "Tidak ada sesi yang dapat dilanjutkan.")
        if len(args) != (2 if cmd in ("setexpire","setlimit") else 1):
            raise store.Denied(f"Gunakan /{cmd} <kode>" + (" <nilai>" if cmd in ("setexpire","setlimit") else ""))
        if cmd == "resume":
            with db.connection() as c:
                session = c.execute("SELECT code FROM share_sessions WHERE sid=? AND uid=?", (args[0],uid)).fetchone()
            if not session:
                raise store.Denied(store.DENIED)
            pending(context, session[0], args[0])
            if await bot.subscription_gate(update, context):
                await proceed(update, context)
            return
        link = await asyncio.to_thread(store.resolve, args[0], bot.CHANNEL_ID)
        store.authorize(link, uid)
        if cmd == "linkinfo":
            return await msg.reply_text(info(link))
        if cmd == "setpassword":
            remember(context, "share_input", (uid,store.now()+300,link["code"],link["revision"],None,None))
            return await msg.reply_text("Kirim password baru 8–128 karakter dalam 5 menit. Batalkan dengan /cancel.")
        value = {"removepassword": (None,None), "revoke":1, "restore":0}.get(cmd)
        if cmd == "setexpire":
            if args[1] not in DURATIONS:
                raise store.Denied("Durasi tersedia · " + ", ".join(DURATIONS))
            value = DURATIONS[args[1]]
        if cmd == "setlimit" and args[1] != "unlimited":
            if not re.fullmatch("[1-9][0-9]{0,8}", args[1]):
                raise store.Denied("Masukkan angka positif hingga 9 digit atau unlimited.")
            value = int(args[1])
        await confirm_prompt(update, context, link, cmd, value)
    except store.Denied as exc:
        await msg.reply_text(str(exc))


def register(app):
    app.add_handler(CommandHandler([*CONTROLS, *REPORTS, "resume"], command))
    app.add_handler(CallbackQueryHandler(confirm, pattern=r"^share:[yn]:[\w-]{16}$"))


def report(cmd, args):
    if len(args) > 1 + (cmd == "ownerfiles") or any(not re.fullmatch("[1-9][0-9]{0,15}", a) for a in args):
        raise store.Denied("Gunakan ID dan nomor halaman positif.")
    if cmd == "ownerfiles" and not args:
        raise store.Denied("/ownerfiles <ID> [halaman]")
    page = int(args[-1]) if len(args) > (cmd == "ownerfiles") else 1
    offset = (page-1)*10
    with db.connection() as c:
        if cmd in ("topfiles","ownerfiles","deliveries"):
            if cmd == "ownerfiles":
                rows = c.execute("""SELECT code,kind,hits FROM share_links WHERE owner=?
                                    ORDER BY created DESC,code LIMIT 10 OFFSET ?""", (int(args[0]),offset))
            elif cmd == "topfiles":
                rows = c.execute("""SELECT file_code,COUNT(*) AS n FROM delivery_events
                                    WHERE success=1 AND file_code IS NOT NULL GROUP BY file_code
                                    ORDER BY n DESC,file_code LIMIT 10 OFFSET ?""", (offset,))
            else:
                rows = c.execute("""SELECT sid,position+1,state,error FROM delivery_events
                                   WHERE state IS NOT NULL AND state!='DELIVERED'
                                   ORDER BY id DESC LIMIT 10 OFFSET ?""", (offset,))
            lines = [" · ".join(str(v if v is not None else "-") for v in r) for r in rows]
            return f"/{cmd} · Halaman {page}\n" + ("\n".join(lines) or "Data kosong.")
        files, size = c.execute("SELECT COUNT(*),SUM(file_size) FROM shared_files").fetchone()
        batches = c.execute("SELECT COUNT(*) FROM batches").fetchone()[0]
        active, expired, off, protected = c.execute("""WITH links AS (
            SELECT l.*, (revoked OR (kind='batch' AND b.status!='active')) AS inactive
            FROM share_links l LEFT JOIN batches b ON l.code=b.token WHERE kind!='item')
            SELECT SUM(NOT inactive AND (expires IS NULL OR expires>?) AND (cap IS NULL OR hits<cap)),
            SUM(expires<=?),SUM(inactive),SUM(digest IS NOT NULL) FROM links""",
            (store.now(),store.now())).fetchone()
        ok, fail, today, unknown = c.execute("""SELECT SUM(success),SUM(state='FAILED' OR
            (state IS NULL AND success=0)),SUM(success=1 AND created_at>=datetime('now','+7 hours',
            'start of day','-7 hours')),SUM(state='UNKNOWN') FROM delivery_events""").fetchone()
        due, legacy = c.execute("SELECT SUM(delivery),SUM(delivery=0) FROM pending_deletions").fetchone()
        return (f"File {files} · Batch {batches}\nEstimasi metadata {size or 0} byte"
                f"\nAktif {active or 0} · Kedaluwarsa {expired or 0} · Nonaktif {off or 0}"
                f"\nBerpassword {protected or 0}\nBerhasil hari ini (WIB) {today or 0}"
                f"\nBerhasil {ok or 0} · Gagal {fail or 0} · Belum pasti {unknown or 0}"
                f"\nAuto-delete tertunda {due or 0} · Jadwal lama ditahan {legacy or 0}")
