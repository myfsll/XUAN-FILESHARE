import asyncio
import logging
import os
import secrets
import sqlite3

from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    ContextTypes, MessageHandler, filters,
)

import sin_fileshare_db as storage
from force_subscribe import (
    check_all_subscriptions, subscription_keyboard, subscription_message,
)

# ================= CONFIG =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")
BOT_USERNAME = os.getenv("BOT_USERNAME", "").lstrip("@")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "-10012345678"))
DELETE_AFTER = int(os.getenv("DELETE_AFTER", "7200"))
ADMIN_IDS = {
    int(value.strip()) for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}
# ==========================================

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("sin-file-share")


def is_admin(update: Update) -> bool:
    return bool(update.effective_user and update.effective_user.id in ADMIN_IDS)


def welcome_keyboard() -> InlineKeyboardMarkup:
    """Two vertical support links shown only on the plain /start welcome."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("REPORT BUG", url="https://t.me/sinserviceorder")],
        [InlineKeyboardButton("HELP / SUPPORT", url="https://t.me/sinserviceorder")],
    ])


def build_admin_help_text() -> str:
    """List only admin commands registered in this bot."""
    return (
        "<b>SIN - FILE SHARE | ADMIN HELP</b>\n\n"
        "<b>1. User Management</b>\n"
        "Belum ada command admin pada kategori ini.\n\n"
        "<b>2. File Management</b>\n"
        "Belum ada command admin pada kategori ini.\n\n"
        "<b>3. Force Subscribe Management</b>\n"
        "/addchannel &lt;CHAT_ID&gt; — Tambah channel wajib; bot harus menjadi admin.\n"
        "/delchannel &lt;CHAT_ID&gt; — Hapus channel wajib berdasarkan CHAT_ID.\n"
        "/channels — Tampilkan daftar channel wajib.\n"
        "/testchannels — Uji akses bot dan status admin pada setiap channel.\n\n"
        "<b>4. Broadcast Management</b>\n"
        "Belum ada command admin pada kategori ini.\n\n"
        "<b>5. Bot Configuration</b>\n"
        "Belum ada command admin pada kategori ini.\n\n"
        "<b>6. Statistics &amp; Monitoring</b>\n"
        "Belum ada command admin pada kategori ini.\n\n"
        "<b>7. Maintenance &amp; Database</b>\n"
        "Belum ada command admin pada kategori ini."
    )


async def admin_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.effective_message.reply_text(
            "⛔ Command /help ini hanya tersedia untuk admin."
        )
        return
    await update.effective_message.reply_text(
        build_admin_help_text(),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def subscription_gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Gate every user entry point. Errors fail closed."""
    channels = storage.list_required_channels()
    if not channels:
        return True

    try:
        results = await check_all_subscriptions(
            context.bot, update.effective_user.id, channels
        )
    except TelegramError:
        logger.exception("Force Subscribe check failed; access denied")
        message = (
            "⚠️ <b>Subscription check is temporarily unavailable.</b>\n"
            "Please try again shortly. Access remains locked until verification succeeds."
        )
        if update.callback_query:
            await update.callback_query.answer(
                "Pemeriksaan gagal. Coba lagi nanti.", show_alert=True
            )
        elif update.effective_message:
            await update.effective_message.reply_text(
                message, parse_mode=ParseMode.HTML
            )
        return False

    missing = [channel for channel, joined in results if not joined]
    if missing:
        if update.callback_query:
            await update.callback_query.answer(
                "Kamu belum bergabung ke semua channel wajib.", show_alert=True
            )
        elif update.effective_message:
            await update.effective_message.reply_text(
                subscription_message(missing),
                reply_markup=subscription_keyboard(missing),
                parse_mode=ParseMode.HTML,
            )
        return False
    return True


# ================= ADMIN: FORCE SUBSCRIBE =================
async def add_channel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    if len(context.args) < 1:
        await update.message.reply_text(
            "Format: /addchannel <CHAT_ID>\n"
            "Bot harus menjadi admin channel dan memiliki izin membuat invite link."
        )
        return

    chat_id = context.args[0]
    if not chat_id.lstrip("-").isdigit():
        await update.message.reply_text("CHAT_ID tidak valid.")
        return

    try:
        chat = await context.bot.get_chat(chat_id)
        bot_member = await context.bot.get_chat_member(chat_id, context.bot.id)
        if getattr(bot_member, "status", None) not in {"administrator", "creator"}:
            await update.message.reply_text(
                "Bot belum menjadi admin channel tersebut. Jadikan bot admin lalu ulangi."
            )
            return
        # Generate the invite URL from this exact channel to prevent wrong-channel buttons.
        if chat.username:
            join_url = f"https://t.me/{chat.username}"
        else:
            join_url = await context.bot.export_chat_invite_link(chat_id)
        storage.add_required_channel(chat_id, chat.title or str(chat_id), join_url)
        await update.message.reply_text(
            f"✅ Force Subscribe ditambahkan: {chat.title}\n"
            f"ID: <code>{chat_id}</code>",
            parse_mode=ParseMode.HTML,
        )
    except TelegramError as exc:
        logger.warning("Cannot configure required channel %s: %s", chat_id, exc)
        await update.message.reply_text(
            "❌ Gagal memverifikasi channel. Pastikan CHAT_ID benar dan bot sudah menjadi admin."
        )


async def del_channel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    if not context.args:
        await update.message.reply_text("Format: /delchannel <CHAT_ID>")
        return
    removed = storage.remove_required_channel(context.args[0])
    await update.message.reply_text(
        "✅ Channel wajib dihapus." if removed else "Channel tidak ditemukan."
    )


async def list_channels(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    channels = storage.list_required_channels()
    if not channels:
        await update.message.reply_text("Belum ada channel wajib.")
        return
    lines = [
        f"• {c['title']} — <code>{c['chat_id']}</code>\n  {c['join_url']}"
        for c in channels
    ]
    await update.message.reply_text(
        "<b>Daftar Force Subscribe:</b>\n" + "\n".join(lines),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def test_channels(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    channels = storage.list_required_channels()
    if not channels:
        await update.message.reply_text("Belum ada channel wajib untuk diuji.")
        return

    lines = []
    for channel in channels:
        try:
            chat = await context.bot.get_chat(channel["chat_id"])
            member = await context.bot.get_chat_member(channel["chat_id"], context.bot.id)
            status = getattr(member, "status", "unknown")
            ok = status in {"administrator", "creator"}
            lines.append(f"{'✅' if ok else '❌'} {chat.title}: bot status <code>{status}</code>")
        except TelegramError as exc:
            logger.warning("Channel access test failed: %s", exc)
            lines.append(f"❌ <code>{channel['chat_id']}</code>: API/access error")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ================= /START =================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        context.user_data["pending_file_code"] = context.args[0]
    if not await subscription_gate(update, context):
        return

    if context.args:
        code = context.args[0]
        context.user_data.pop("pending_file_code", None)
        data = storage.get_file(code)
        if not data:
            await update.message.reply_text("❌ Invalid or unavailable link.")
            return

        await update.message.reply_text("⏳ Fetching your file...")
        chat_id = update.effective_chat.id
        try:
            if data["file_type"] == "photo":
                sent = await context.bot.send_photo(
                    chat_id, data["file_id"], caption=data["caption"]
                )
            elif data["file_type"] == "video":
                sent = await context.bot.send_video(
                    chat_id, data["file_id"], caption=data["caption"]
                )
            elif data["file_type"] == "audio":
                sent = await context.bot.send_audio(
                    chat_id, data["file_id"], caption=data["caption"]
                )
            else:
                sent = await context.bot.send_document(
                    chat_id, data["file_id"], caption=data["caption"]
                )
            await context.bot.send_message(
                chat_id,
                "⚠️ <b>SECURITY NOTICE</b>\n\n"
                f"This file will be automatically deleted from your chat in "
                f"<b>{DELETE_AFTER // 3600} hours</b>.\n"
                "Please download or save it immediately.",
                parse_mode=ParseMode.HTML,
            )
            asyncio.create_task(auto_delete(context, chat_id, sent.message_id))
        except TelegramError:
            logger.exception("Failed to deliver shared file %s", code)
            await update.message.reply_text(
                "❌ File gagal dikirim. Silakan coba lagi atau hubungi admin."
            )
        return

    await update.message.reply_text(
        "Halo, selamat datang di SIN - FILE SHARE!\n\n"
        "Nikmati layanan berbagi file melalui Telegram dengan mudah, cepat, dan praktis.\n\n"
        "Gunakan bot ini untuk mengakses file yang dibagikan melalui link SIN - FILE SHARE.\n\n"
        "Jika menemukan kendala atau bug, silakan hubungi layanan support kami.\n\n"
        "Selamat menggunakan SIN - FILE SHARE!",
        reply_markup=welcome_keyboard(),
    )


# ================= FILE UPLOAD =================
async def handle_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await subscription_gate(update, context):
        return

    msg = update.effective_message
    if not (msg.photo or msg.video or msg.document or msg.audio):
        return

    status = await msg.reply_text("⏳ Uploading & securing your file...")
    try:
        forwarded = await msg.forward(chat_id=CHANNEL_ID)
        if forwarded.photo:
            file_id, file_type = forwarded.photo[-1].file_id, "photo"
        elif forwarded.video:
            file_id, file_type = forwarded.video.file_id, "video"
        elif forwarded.audio:
            file_id, file_type = forwarded.audio.file_id, "audio"
        elif forwarded.document:
            file_id, file_type = forwarded.document.file_id, "document"
        else:
            raise ValueError("Unsupported Telegram media type")

        code = secrets.token_urlsafe(9)
        storage.save_file(code, file_id, file_type, forwarded.caption)

        username = BOT_USERNAME
        if not username:
            me = await context.bot.get_me()
            username = me.username
        link = f"https://t.me/{username}?start={code}"
        await status.edit_text(
            "✅ <b>Reusable File Link Generated</b>\n\n"
            f"🔗 <b>Share Link:</b>\n<code>{link}</code>\n\n"
            "Link ini dapat digunakan berulang kali oleh banyak pengguna.",
            parse_mode=ParseMode.HTML,
        )
    except (TelegramError, ValueError, sqlite3.Error):
        logger.exception("File upload/storage failed")
        await status.edit_text(
            "❌ Upload gagal. Periksa akses bot ke channel storage dan coba lagi."
        )


# ================= SUBSCRIPTION CALLBACK =================
async def check_subscription_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not await subscription_gate(update, context):
        return
    await query.answer()

    code = context.user_data.pop("pending_file_code", None)
    if code:
        data = storage.get_file(code)
        if not data:
            await query.edit_message_text("❌ Link file tidak ditemukan atau sudah tidak tersedia.")
            return
        try:
            if data["file_type"] == "photo":
                sent = await context.bot.send_photo(query.message.chat_id, data["file_id"], caption=data["caption"])
            elif data["file_type"] == "video":
                sent = await context.bot.send_video(query.message.chat_id, data["file_id"], caption=data["caption"])
            elif data["file_type"] == "audio":
                sent = await context.bot.send_audio(query.message.chat_id, data["file_id"], caption=data["caption"])
            else:
                sent = await context.bot.send_document(query.message.chat_id, data["file_id"], caption=data["caption"])
            await context.bot.send_message(
                query.message.chat_id,
                "✅ Subscription verified. File berhasil dikirim.",
            )
            asyncio.create_task(auto_delete(context, query.message.chat_id, sent.message_id))
            await query.edit_message_text("✅ Subscription verified. File berhasil dikirim.")
        except TelegramError:
            logger.exception("File delivery after subscription verification failed")
            await query.edit_message_text("❌ Verifikasi berhasil, tetapi file gagal dikirim. Coba buka ulang link.")
        return

    try:
        await query.edit_message_text(
            "✅ <b>Subscription verified.</b>\nAkses telah dibuka.",
            parse_mode=ParseMode.HTML,
        )
    except TelegramError:
        pass


async def auto_delete(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int):
    await asyncio.sleep(DELETE_AFTER)
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
    except TelegramError:
        logger.info("Auto-delete skipped for %s/%s", chat_id, message_id)


def main():
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN":
        raise RuntimeError("Set BOT_TOKEN in the hosting environment.")
    if CHANNEL_ID == -10012345678:
        logger.warning("CHANNEL_ID is still the example value; configure your storage channel.")

    storage.init_db()
    app = Application.builder().token(BOT_TOKEN).job_queue(None).build()

    app.add_handler(CommandHandler("addchannel", add_channel))
    app.add_handler(CommandHandler("delchannel", del_channel))
    app.add_handler(CommandHandler("channels", list_channels))
    app.add_handler(CommandHandler("testchannels", test_channels))
    app.add_handler(CommandHandler("help", admin_help))
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(
        check_subscription_callback, pattern="^sin_check_subscription$"
    ))
    app.add_handler(MessageHandler(
        filters.PHOTO | filters.VIDEO | filters.AUDIO | filters.Document.ALL,
        handle_upload,
    ))

    logger.info("SIN - FILE SHARE started; persistent link storage enabled.")
    app.run_polling()


if __name__ == "__main__":
    main()
