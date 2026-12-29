"""Admin commands for configuring the SIN HUB start/welcome text.

The existing SIN DISTRICT keyboard and navigation are deliberately untouched.
"""
import html
import string
import sqlite3
import re

from telegram.constants import ParseMode
from telegram.error import TelegramError
import sin_fileshare_db as db
from telegram.ext import CommandHandler

DEFAULT_WELCOME = (
    "<b>SIN DISTRICT — DIGITAL STORE</b>\n"
    "Pilih layanan toko yang ingin kamu gunakan."
)
MAX_WELCOME_UTF16 = 900


async def send_welcome(bot, chat_id, user):
    """Send the configured welcome independently; never block the main menu."""
    rendered = render_welcome(user)
    try:
        return await bot.send_message(
            chat_id=chat_id, text=rendered, parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except TelegramError:
        # Invalid custom HTML must not prevent the user from receiving the menu.
        plain = html.unescape(re.sub(r"<[^>]*>", "", rendered))
        if plain.strip() and plain != rendered:
            try:
                return await bot.send_message(
                    chat_id=chat_id, text=plain,
                    disable_web_page_preview=True,
                )
            except TelegramError:
                pass
        # A send failure is intentionally contained so /start can continue.
        import logging
        logging.getLogger("sin-file-share").exception(
            "Welcome message could not be sent chat_id=%s", chat_id
        )
        return None

def _admin(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)


def render_welcome(user, fallback=DEFAULT_WELCOME):
    try:
        template = db.get_setting("welcome_message", "") or fallback
    except sqlite3.Error:
        # Unit-test/early-startup databases may not have completed migrations yet.
        template = fallback
    first = html.escape(getattr(user, "first_name", "") or "Pengguna")
    last = html.escape(getattr(user, "last_name", "") or "")
    username = getattr(user, "username", None)
    username_text = "@" + html.escape(username) if username else ""
    user_id = int(getattr(user, "id", 0) or 0)
    mention = f'<a href="tg://user?id={user_id}">{first}</a>' if user_id else first
    values = {
        "first": first,
        "last": last,
        "username": username_text,
        "mention": mention,
        "id": str(user_id),
    }
    try:
        return template.format_map(values)
    except (KeyError, ValueError):
        # A malformed stored placeholder must never prevent /start from opening.
        return fallback


async def set_welcome(update, context):
    message = update.effective_message
    if not _admin(update):
        await message.reply_text("⛔ Command ini hanya untuk admin.")
        return
    if update.effective_chat.type != "private":
        await message.reply_text("Demi keamanan, atur welcome message melalui chat pribadi bot.")
        return
    template = (message.text.partition(" ")[2] if message.text else "").strip()
    if not template:
        await message.reply_text(
            "Format: /setwelcome <teks welcome>\n"
            "Contoh: /setwelcome Halo {first}, selamat datang di SIN HUB!\n\n"
            "Placeholder: {first}, {last}, {username}, {mention}, {id}. "
            "Format HTML Telegram didukung."
        )
        return
    if len(template.encode("utf-16-le")) // 2 > MAX_WELCOME_UTF16:
        await message.reply_text(
            f"Welcome message terlalu panjang. Maksimal {MAX_WELCOME_UTF16} unit UTF-16 "
            "agar tetap muat pada menu."
        )
        return
    # Validate placeholder names before persisting the new template.
    allowed = {"first", "last", "username", "mention", "id"}
    try:
        for _, field_name, _, _ in string.Formatter().parse(template):
            if field_name is not None and field_name not in allowed:
                raise ValueError(f"unknown placeholder {{{field_name}}}")
    except ValueError as exc:
        await message.reply_text(
            f"Placeholder tidak valid: {exc}. Gunakan {', '.join('{' + item + '}' for item in sorted(allowed))}."
        )
        return
    db.set_setting("welcome_message", template)
    await message.reply_text(
        "✅ Welcome message SIN HUB berhasil diperbarui.\n"
        "Keyboard, tombol, callback, dan navigasi tetap sama."
    )


async def get_welcome(update, context):
    if not _admin(update):
        await update.effective_message.reply_text("⛔ Command ini hanya untuk admin.")
        return
    template = db.get_setting("welcome_message", "") or DEFAULT_WELCOME
    await update.effective_message.reply_text(
        "<b>WELCOME MESSAGE SAAT INI</b>\n\n" + template,
        parse_mode="HTML",
    )


async def reset_welcome(update, context):
    if not _admin(update):
        await update.effective_message.reply_text("⛔ Command ini hanya untuk admin.")
        return
    db.set_setting("welcome_message", "")
    await update.effective_message.reply_text(
        "✅ Welcome message dikembalikan ke teks default SIN DISTRICT."
    )


async def legacy_welcome_callback(update, context):
    query = update.callback_query
    if not query or not query.data:
        return
    if not query.message or query.message.chat_id != query.from_user.id:
        await query.answer(
            "Menu ini hanya dapat digunakan oleh pemilik chat.",
            show_alert=True,
        )
        return
    user = db.get_user(query.from_user.id)
    if user and user.get("is_banned"):
        await query.answer("Akun diblokir.", show_alert=True)
        return
    await query.answer("Menu telah diperbarui ke SIN DISTRICT.")
    import sin_district
    await sin_district.show_shop_menu(update, context, edit=True)


def register(app):
    app.add_handler(CommandHandler("setwelcome", set_welcome))
    app.add_handler(CommandHandler("getwelcome", get_welcome))
    app.add_handler(CommandHandler("resetwelcome", reset_welcome))
    app.add_handler(__import__("telegram.ext", fromlist=["CallbackQueryHandler"]).CallbackQueryHandler(
        legacy_welcome_callback, pattern=r"^welcome:"
    ))
