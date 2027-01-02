"""Reusable multi-file batch upload and delivery helpers."""
import asyncio
import secrets
from telegram import InlineKeyboardMarkup
from keyboard_layout import navigation
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.constants import ParseMode
from telegram.error import TelegramError, RetryAfter
import sin_fileshare_db as db
import sin_media

def upload_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📤 Tambah file", callback_data="sin_batch_add")],
        [InlineKeyboardButton("✅ Selesai", callback_data="sin_batch_finish")],
        [InlineKeyboardButton("❌ Batal", callback_data="sin_batch_cancel")],
    ])

async def deliver_file(bot, chat_id, item):
    kwargs = {
        "caption": item.get("caption"),
        "protect_content": db.get_setting("protect_content", "OFF") == "ON",
    }
    for attempt in range(2):
        try:
            return await sin_media.send_media(
                bot, chat_id, item["file_id"], item["file_type"], **kwargs
            )
        except RetryAfter as wait:
            if attempt:
                raise
            delay = wait.retry_after
            await asyncio.sleep((delay.total_seconds() if hasattr(delay, "total_seconds") else float(delay)) + 1)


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
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text("File Share hanya dapat digunakan melalui chat pribadi dengan bot.")
        return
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
    await update.effective_message.reply_text("📦 Mode batch aktif. Kirim file satu per satu, lalu tekan Selesai.", reply_markup=upload_keyboard())

async def capture(update, context, bot, gate, storage_channel_id):
    if update.effective_chat.type != "private":
        return True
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
        await update.effective_message.reply_text(f"Batas {limit} file per batch tercapai. Tekan Selesai.")
        return True
    msg = update.effective_message
    status = await msg.reply_text("⏳ Menyimpan file batch...")
    try:
        forwarded = await msg.forward(chat_id=storage_channel_id)
        stored_media, kind = sin_media.get_media(forwarded)
        if not stored_media:
            raise ValueError("Tipe media Telegram tidak didukung")
        media, _ = sin_media.get_media(msg)
        code = secrets.token_urlsafe(9)
        db.save_file(code, stored_media.file_id, kind, forwarded.caption, owner_id=update.effective_user.id,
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
    nav = InlineKeyboardMarkup(navigation("hub:files"))
    if q.data == "sin_batch_cancel":
        if session:
            await discard_session(session, bot)
        context.user_data.pop("sin_batch_upload", None)
        await q.edit_message_text("Upload batch dibatalkan.", reply_markup=nav); return
    if not session:
        await q.edit_message_text("Sesi batch berakhir. Gunakan /createbatch.", reply_markup=nav); return
    if q.data == "sin_batch_add":
        await q.edit_message_text(f"Kirim file berikutnya. Total saat ini: {len(session['codes'])}.", reply_markup=upload_keyboard()); return
    if q.data == "sin_batch_finish":
        if not session["codes"]:
            await q.edit_message_text("Batch kosong. Kirim minimal satu file atau batalkan.", reply_markup=upload_keyboard()); return
        batch_id = "B" + secrets.token_hex(5).upper()
        token = "b_" + secrets.token_urlsafe(12)
        db.save_batch(batch_id, token, update.effective_user.id, session["codes"])
        context.user_data.pop("sin_batch_upload", None)
        username = bot_username
        if not username:
            username = (await bot.get_me()).username
        link = f"https://t.me/{username}?start={token}"
        await q.edit_message_text(
            f"✅ <b>Batch berhasil dibuat</b>\nBatch ID: <code>{batch_id}</code>\nJumlah file: {len(session['codes'])}\nTautan pribadi\n<code>{link}</code>",
            parse_mode=ParseMode.HTML, reply_markup=nav)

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
