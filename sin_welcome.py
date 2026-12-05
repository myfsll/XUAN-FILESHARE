"""Welcome navigation and user bug/support reporting for XUAN-FILESHARE."""
import html
import logging
from datetime import datetime, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, filters

import sin_fileshare_db as db

logger = logging.getLogger("sin-welcome")

REPORT_CATEGORIES = {
    "bot": "Bug pada bot",
    "upload": "File Share / pembuatan link",
    "access": "Akses atau download file",
    "product": "Pemilihan produk VIP",
    "checkout": "Checkout / pembayaran",
    "other": "Pertanyaan lainnya",
}


def _button(text, callback_data, style=None):
    kwargs = {"text": text, "callback_data": callback_data}
    if style:
        kwargs["style"] = style
    return InlineKeyboardButton(**kwargs)


def welcome_keyboard():
    from keyboard_layout import build_two_column_keyboard
    return build_two_column_keyboard([
        _button("[ SIN DISTRICT ]", "welcome:district", "success"),
        _button("[ FILE SHARE ]", "welcome:fileshare", "success"),
        _button("[ REPORT BUG/CS ]", "welcome:report", "success"),
    ])


def _back_welcome():
    return InlineKeyboardMarkup([[_button("KEMBALI KE WELCOME", "welcome:home", "danger")]])


def _report_keyboard():
    from keyboard_layout import build_two_column_keyboard, build_single_column_keyboard
    buttons = [
        _button("Bug pada bot", "report:category:bot", "primary"),
        _button("File Share / pembuatan link", "report:category:upload", "primary"),
        _button("Akses atau download file", "report:category:access", "primary"),
        _button("Pemilihan produk VIP", "report:category:product", "primary"),
        _button("Checkout / pembayaran", "report:category:checkout", "primary"),
        _button("Pertanyaan lainnya", "report:category:other", "primary"),
    ]
    rows = list(build_two_column_keyboard(buttons).inline_keyboard)
    rows.extend(build_single_column_keyboard([
        _button("KEMBALI KE WELCOME", "welcome:home", "danger")
    ]).inline_keyboard)
    return InlineKeyboardMarkup(rows)


async def _edit_or_send(query, text, markup=None):
    message = query.message
    if message.text is not None:
        await message.edit_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
    elif message.caption is not None or message.photo or message.video or message.document:
        await message.edit_caption(caption=text, reply_markup=markup, parse_mode=ParseMode.HTML)
    else:
        await message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


async def show_welcome(update, context, edit=False):
    # Returning to the landing page cancels any unfinished report draft.
    context.user_data.pop("sin_report_category", None)
    context.user_data.pop("sin_report_pending", None)
    custom = db.get_setting(
        "welcome_text",
        "Halo, selamat datang di XUAN-FILESHARE!\n\n"
        "Nikmati layanan Telegram dengan mudah, cepat, dan praktis.\n\n"
        "Gunakan bot ini untuk mengakses toko digital SIN DISTRICT atau membuat "
        "link berbagi file melalui FILE SHARE.\n\n"
        "Jika menemukan kendala atau bug, silakan gunakan REPORT BUG/CS.\n\n"
        "Selamat menggunakan XUAN-FILESHARE!"
    )
    first_name = getattr(update.effective_user, "first_name", None) or "Pengguna"
    custom = str(custom or "Halo, selamat datang di XUAN-FILESHARE!").replace("{first_name}", first_name)
    text = (
        "<b>WELCOME TO XUAN-FILESHARE</b>\n\n"
        f"{html.escape(custom)}\n\n"
        "Satu bot untuk dua layanan:\n"
        "• SIN DISTRICT — toko akses digital Telegram.\n"
        "• FILE SHARE — ubah file menjadi link yang dapat dibagikan.\n\n"
        "Pilih layanan atau laporkan kendala melalui tombol di bawah."
    )
    import sin_banners
    await sin_banners.render_page(
        update, context, "welcome", text, welcome_keyboard(), edit=edit
    )


async def show_report_menu(update, context, edit=False):
    text = (
        "<b>REPORT BUG / CUSTOMER SERVICE</b>\n\n"
        "Pilih kategori laporan. Setelah itu, kirim penjelasan masalah secara tertulis.\n"
        "Laporan akan diteruskan kepada admin."
    )
    if edit and update.callback_query:
        await _edit_or_send(update.callback_query, text, _report_keyboard())
    else:
        await update.effective_message.reply_text(
            text, reply_markup=_report_keyboard(), parse_mode=ParseMode.HTML
        )


async def welcome_callback(update, context):
    query = update.callback_query
    if not query or not query.data:
        return
    if not query.message or query.message.chat_id != query.from_user.id:
        await query.answer("Menu ini hanya dapat digunakan oleh pemilik chat.", show_alert=True)
        return
    user = db.get_user(query.from_user.id)
    if user and user.get("is_banned"):
        await query.answer("Akun diblokir.", show_alert=True)
        return
    await query.answer()
    action = query.data.split(":", 1)[1]
    if action == "home":
        await show_welcome(update, context, edit=True)
    elif action == "district":
        import sin_district
        await sin_district.show_shop_menu(update, context, edit=True)
    elif action == "fileshare":
        text = (
            "<b>FILE SHARE — FILE TO LINK</b>\n\n"
            "Kirim foto, video, audio, atau dokumen ke bot untuk membuat link berbagi.\n"
            "File disimpan pada channel storage dan link dapat digunakan berulang kali."
        )
        await _edit_or_send(query, text, _back_welcome())
    elif action == "report":
        context.user_data.pop("sin_report_category", None)
        context.user_data.pop("sin_report_pending", None)
        await show_report_menu(update, context, edit=True)
    else:
        await _edit_or_send(query, "Menu tidak dikenal.", _back_welcome())


async def report_callback(update, context):
    query = update.callback_query
    if not query or not query.data:
        return
    if not query.message or query.message.chat_id != query.from_user.id:
        await query.answer("Menu ini hanya dapat digunakan oleh pemilik chat.", show_alert=True)
        return
    user = db.get_user(query.from_user.id)
    if user and user.get("is_banned"):
        await query.answer("Akun diblokir.", show_alert=True)
        return
    parts = query.data.split(":")
    await query.answer()
    if len(parts) == 3 and parts[1] == "category" and parts[2] in REPORT_CATEGORIES:
        context.user_data["sin_report_category"] = parts[2]
        context.user_data["sin_report_pending"] = True
        await _edit_or_send(
            query,
            "<b>KIRIM DETAIL LAPORAN</b>\n\n"
            f"Kategori: {html.escape(REPORT_CATEGORIES[parts[2]])}\n"
            "Ketik penjelasan masalah secara lengkap pada chat ini. Maksimal 3.000 karakter.",
            InlineKeyboardMarkup([[_button("BATAL / KEMBALI", "report:cancel")]]),
        )
    elif query.data == "report:cancel":
        context.user_data.pop("sin_report_category", None)
        context.user_data.pop("sin_report_pending", None)
        await show_report_menu(update, context, edit=True)
    else:
        await _edit_or_send(query, "Kategori laporan tidak valid.", _report_keyboard())


def _save_report(user, category, message):
    with db.connection() as conn:
        cur = conn.execute(
            """INSERT INTO sin_reports(user_id,username,first_name,category,report_text,status)
               VALUES(?,?,?,?,?,'pending')""",
            (
                int(user.id), getattr(user, "username", None),
                getattr(user, "first_name", None), category, message,
            ),
        )
        row_id = cur.lastrowid
        row = conn.execute(
            "SELECT created_at FROM sin_reports WHERE report_id=?", (row_id,)
        ).fetchone()
    return row_id, row["created_at"]


async def receive_report(update, context):
    if not context.user_data.get("sin_report_pending"):
        return
    message = (update.effective_message.text or "").strip()
    if not message:
        await update.effective_message.reply_text("Isi laporan tidak boleh kosong.")
        return
    if len(message) > 3000:
        await update.effective_message.reply_text("Laporan maksimal 3.000 karakter. Ringkas lalu kirim kembali.")
        return

    category_key = context.user_data.get("sin_report_category", "other")
    category = REPORT_CATEGORIES.get(category_key, REPORT_CATEGORIES["other"])
    report_id, created_at = _save_report(update.effective_user, category, message)
    context.user_data.pop("sin_report_pending", None)
    context.user_data.pop("sin_report_category", None)

    import bot
    username = getattr(update.effective_user, "username", None)
    admin_text = (
        "<b>LAPORAN BARU — XUAN-FILESHARE</b>\n"
        f"ID Laporan: <code>#{report_id}</code>\n"
        f"User ID: <code>{update.effective_user.id}</code>\n"
        f"Username: @{html.escape(username or '-')}\n"
        f"Nama: {html.escape(update.effective_user.first_name or '-')}\n"
        f"Waktu (UTC): <code>{html.escape(created_at)}</code>\n"
        f"Kategori: <b>{html.escape(category)}</b>\n\n"
        f"{html.escape(message)}"
    )
    delivered = 0
    for admin_id in bot.ADMIN_IDS:
        try:
            await context.bot.send_message(
                chat_id=admin_id, text=admin_text, parse_mode=ParseMode.HTML
            )
            delivered += 1
        except TelegramError:
            logger.exception("Could not deliver report #%s to admin %s", report_id, admin_id)

    with db.connection() as conn:
        conn.execute(
            "UPDATE sin_reports SET status=? WHERE report_id=?",
            ("sent" if delivered else "notification_failed", report_id),
        )
    if delivered:
        await update.effective_message.reply_text(
            f"Laporan #{report_id} berhasil dikirim kepada admin. Terima kasih."
        )
    else:
        await update.effective_message.reply_text(
            f"Laporan #{report_id} sudah tersimpan, tetapi notifikasi admin belum berhasil dikirim. "
            "Silakan coba lagi nanti atau hubungi admin secara langsung."
        )


async def reports_command(update, context):
    import bot
    if not bot.is_admin(update):
        return
    with db.connection() as conn:
        rows = conn.execute(
            """SELECT report_id,user_id,category,status,created_at
               FROM sin_reports ORDER BY report_id DESC LIMIT 20"""
        ).fetchall()
    if not rows:
        await update.effective_message.reply_text("Belum ada laporan.")
        return
    lines = [
        f"#{r['report_id']} | user {r['user_id']} | {r['category']} | {r['status']} | {r['created_at']}"
        for r in rows
    ]
    await update.effective_message.reply_text("<b>20 LAPORAN TERBARU</b>\n" + "\n".join(lines), parse_mode=ParseMode.HTML)


def init_db():
    with db.connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS sin_reports (
            report_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            first_name TEXT,
            category TEXT NOT NULL,
            report_text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")


def register(app):
    init_db()
    app.add_handler(CallbackQueryHandler(welcome_callback, pattern=r"^welcome:"))
    app.add_handler(CallbackQueryHandler(report_callback, pattern=r"^report:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receive_report))
    app.add_handler(CommandHandler("reports", reports_command))
