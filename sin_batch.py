"""Reusable multi-file batch upload and delivery helpers."""
import asyncio
import secrets
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import TelegramError, RetryAfter
import sin_fileshare_db as db

def upload_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("ADD MORE FILES", callback_data="sin_batch_add")],
        [InlineKeyboardButton("FINISH UPLOAD", callback_data="sin_batch_finish")],
        [InlineKeyboardButton("CANCEL", callback_data="sin_batch_cancel")],
    ])

async def deliver_file(bot, chat_id, item):
    args = (chat_id, item["file_id"])
    kwargs = {
        "caption": item.get("caption"),
        "protect_content": db.get_setting("protect_content", "OFF") == "ON",
    }
    kind = item["file_type"]
    for attempt in range(2):
        try:
            if kind == "photo": return await bot.send_photo(*args, **kwargs)
            if kind == "video": return await bot.send_video(*args, **kwargs)
            if kind == "audio": return await bot.send_audio(*args, **kwargs)
            return await bot.send_document(*args, **kwargs)
        except RetryAfter as wait:
            if attempt:
                raise
            await asyncio.sleep(float(wait.retry_after) + 1)

async def discard_session(session, bot):
    for code in session.get("codes", []):
        stored = db.get_file(code)
        if stored and stored.get("storage_message_id") and stored.get("storage_chat_id"):
            try:
                await bot.delete_message(chat_id=stored["storage_chat_id"], message_id=stored["storage_message_id"])
            except TelegramError:
                pass
        db.delete_file_if_unreferenced(code)


async def begin(update, context, gate):
    db.register_user(update.effective_user)
    user = db.get_user(update.effective_user.id)
    if user and user["is_banned"]:
        await update.effective_message.reply_text("⛔ Akun kamu diblokir dari penggunaan bot."); return
    import bot as core
    if db.get_setting("maintenance", "OFF") == "ON" and not core.is_admin(update):
        await update.effective_message.reply_text("🛠 Bot sedang maintenance."); return
    if not await gate(update, context): return
    if context.user_data.get("sin_batch_upload") is not None:
        await update.effective_message.reply_text("Selesaikan atau batalkan sesi batch yang sedang berjalan."); return
    context.user_data["sin_batch_upload"] = {"codes": [], "created": asyncio.get_running_loop().time(), "owner_id": update.effective_user.id}
    await update.effective_message.reply_text("📦 Mode batch aktif. Kirim file satu per satu, lalu tekan FINISH UPLOAD.", reply_markup=upload_keyboard())

async def capture(update, context, bot, gate, storage_channel_id):
    session = context.user_data.get("sin_batch_upload")
    if not session: return False
    if asyncio.get_running_loop().time() - session["created"] > 7200:
        await discard_session(session, bot)
        context.user_data.pop("sin_batch_upload", None)
        await update.effective_message.reply_text("Sesi batch kedaluwarsa. Gunakan /createbatch untuk memulai lagi.")
        return True
    if not await gate(update, context): return True
    limit = max(1, min(100, int(db.get_setting("batch_limit", "20"))))
    if len(session["codes"]) >= limit:
        await update.effective_message.reply_text(f"Batas {limit} file per batch tercapai. Tekan FINISH UPLOAD.")
        return True
    msg = update.effective_message
    status = await msg.reply_text("⏳ Menyimpan file batch...")
    try:
        forwarded = await msg.forward(chat_id=storage_channel_id)
        if forwarded.photo: file_id, kind = forwarded.photo[-1].file_id, "photo"
        elif forwarded.video: file_id, kind = forwarded.video.file_id, "video"
        elif forwarded.audio: file_id, kind = forwarded.audio.file_id, "audio"
        elif forwarded.document: file_id, kind = forwarded.document.file_id, "document"
        else: raise ValueError("Tipe media tidak didukung")
        media = msg.document or msg.video or msg.audio or (msg.photo[-1] if msg.photo else None)
        code = secrets.token_urlsafe(9)
        db.save_file(code, file_id, kind, forwarded.caption, owner_id=update.effective_user.id,
                     file_name=getattr(media, "file_name", None), file_size=getattr(media, "file_size", None),
                     storage_message_id=forwarded.message_id, storage_chat_id=storage_channel_id)
        session["codes"].append(code)
        await status.edit_text(f"✅ File diterima: {len(session['codes'])}/{limit}", reply_markup=upload_keyboard())
    except Exception:
        import logging
        logging.exception("Batch upload failed")
        await status.edit_text("❌ Gagal menyimpan file. Coba lagi.")
    return True

async def action(update, context, bot, bot_username):
    q = update.callback_query
    session = context.user_data.get("sin_batch_upload")
    if session and q.from_user.id != session["owner_id"]:
        await q.answer("Sesi ini milik pengguna lain.", show_alert=True)
        return
    await q.answer()
    if session and asyncio.get_running_loop().time() - session["created"] > 7200:
        await discard_session(session, bot)
        context.user_data.pop("sin_batch_upload", None)
        session = None
    if q.data == "sin_batch_cancel":
        if session:
            await discard_session(session, bot)
        context.user_data.pop("sin_batch_upload", None)
        await q.edit_message_text("Upload batch dibatalkan."); return
    if not session:
        await q.edit_message_text("Sesi batch berakhir. Gunakan /createbatch."); return
    if q.data == "sin_batch_add":
        await q.edit_message_text(f"Kirim file berikutnya. Total saat ini: {len(session['codes'])}."); return
    if q.data == "sin_batch_finish":
        if not session["codes"]:
            await q.edit_message_text("Batch kosong. Kirim minimal satu file atau batalkan."); return
        batch_id = "B" + secrets.token_hex(5).upper()
        token = "b_" + secrets.token_urlsafe(12)
        db.save_batch(batch_id, token, update.effective_user.id, session["codes"])
        context.user_data.pop("sin_batch_upload", None)
        username = bot_username
        if not username:
            username = (await bot.get_me()).username
        link = f"https://t.me/{username}?start={token}"
        await q.edit_message_text(
            f"✅ <b>Batch berhasil dibuat</b>\nBatch ID: <code>{batch_id}</code>\nJumlah file: {len(session['codes'])}\nLink reusable:\n<code>{link}</code>",
            parse_mode=ParseMode.HTML)

async def deliver_batch(bot, context, chat_id, batch, user_id):
    ok = failed = 0
    db.record_batch_access(batch["batch_id"])
    for item in batch["files"]:
        try:
            sent = await deliver_file(bot, chat_id, item)
            db.record_delivery(user_id, file_code=item["code"], batch_id=batch["batch_id"], success=True)
            ok += 1
        except TelegramError:
            db.record_delivery(user_id, file_code=item["code"], batch_id=batch["batch_id"], success=False)
            failed += 1
    return ok, failed
