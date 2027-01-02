"""Persistent Telegram banner management for SIN DISTRICT and XUAN-FILESHARE."""
from contextlib import nullcontext
import logging
import html
import sqlite3
from sin_ui import timestamp

from telegram import InputMediaPhoto
from telegram.error import TelegramError, BadRequest, TimedOut, RetryAfter
from telegram.ext import CommandHandler

import sin_fileshare_db as db

logger = logging.getLogger("sin-banners")
BANNER_TYPES = {
    "restock": "Notifikasi stok",
    "payment": "Pembayaran",
    "cart": "Keranjang",
    "checkout": "Checkout",
    "categories": "Kategori",
    "preview": "Detail",
    "search": "Pencarian",
    "filter": "Filter",
    "welcome": "SIN-HUB",
    "profile": "Profil",
    "fileshare": "File Share",
    "history": "Riwayat pesanan",
    "support": "Pusat bantuan",
    "district": "SIN DISTRICT menu",
    "listvip": "LIST VIP",
    "bulkvip": "BORONG VIP",
}


def init_db():
    with db.connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS sin_banners (
            banner_type TEXT NOT NULL,
            product_id INTEGER NOT NULL DEFAULT 0,
            file_id TEXT NOT NULL,
            updated_by INTEGER NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (banner_type, product_id)
        )""")


def get_banner(banner_type, product_id=None):
    try:
        with db.connection() as conn:
            row = conn.execute(
                "SELECT file_id FROM sin_banners WHERE banner_type=? AND product_id=?",
                (str(banner_type), int(product_id or 0)),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table: sin_banners" in str(exc):
            return None
        raise
    return row["file_id"] if row else None


def save_banner(banner_type, file_id, admin_id, product_id=None, *, conn=None):
    if not file_id:
        raise ValueError("Telegram file_id kosong.")
    if conn is None:
        init_db()
    with (db.connection() if conn is None else nullcontext(conn)) as conn:
        conn.execute(
            """INSERT INTO sin_banners(banner_type,product_id,file_id,updated_by)
               VALUES(?,?,?,?)
               ON CONFLICT(banner_type,product_id) DO UPDATE SET
                 file_id=excluded.file_id,updated_by=excluded.updated_by,
                 updated_at=CURRENT_TIMESTAMP""",
            (str(banner_type), int(product_id or 0), str(file_id), int(admin_id)),
        )


def delete_banner(banner_type, product_id=None):
    init_db()
    with db.connection() as conn:
        cur = conn.execute(
            "DELETE FROM sin_banners WHERE banner_type=? AND product_id=?",
            (str(banner_type), int(product_id or 0)),
        )
        return cur.rowcount > 0


def list_banners(page=1, samples=False):
    """The admin list reads one bounded page and fetches product names in the same query."""
    with db.connection() as conn:
        if samples:
            query = """SELECT b.product_id,p.name FROM sin_banners b LEFT JOIN district_products p
                       ON p.product_id=b.product_id WHERE b.banner_type='product' ORDER BY b.product_id"""
        else:
            query = """SELECT banner_type,product_id,updated_by,updated_at
                       FROM sin_banners ORDER BY banner_type,product_id"""
        return [dict(row) for row in conn.execute(query + " LIMIT 13 OFFSET ?", ((page - 1) * 12,))]


def _page(context):
    args = getattr(context, "args", None) or []
    return (
        int(args[0])
        if args and args[0].isascii() and args[0].isdigit() and 0 < len(args[0]) <= 8 and int(args[0])
        else 1
    )


async def _send_banner_page(bot_client, chat_id, file_id, text, reply_markup=None):
    """Send a banner even when page text exceeds Telegram's 1024-char caption limit."""
    if len(text.encode("utf-16-le")) <= 2048:
        return await bot_client.send_photo(
            chat_id=chat_id, photo=file_id, caption=text,
            reply_markup=reply_markup, parse_mode="HTML",
        )

    # Long catalog text cannot be used as a photo caption. Send the banner first,
    # then the complete text with the interactive keyboard on the text message.
    photo_message = await bot_client.send_photo(chat_id=chat_id, photo=file_id)
    try:
        return await bot_client.send_message(
            chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="HTML"
        )
    except TelegramError:
        # Do not leave an orphaned banner if the accompanying text cannot be sent.
        try:
            await photo_message.delete()
        except TelegramError:
            logger.warning("Could not remove banner after text send failure", exc_info=True)
        raise


async def _send(bot, chat_id, file_id, text, markup):
    if file_id:
        try:
            return await _send_banner_page(bot, chat_id, file_id, text, markup)
        except (TimedOut, RetryAfter):
            raise
        except TelegramError:
            logger.warning("Banner unavailable, using text")
    return await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup, parse_mode="HTML")


async def render_page(target, context, banner_type, text, reply_markup=None, edit=False, product_id=None):
    """Only replace callback menus. Command messages always belong to the user."""
    query = getattr(target, "callback_query", None)
    message = query.message if query else None
    chat_id = message.chat_id if message else target.effective_chat.id
    file_id = get_banner(banner_type, product_id)
    if edit and message:
        photos = getattr(message, "photo", None)
        fits = len(text.encode("utf-16-le")) <= 2048
        try:
            if file_id and fits:
                if photos and getattr(photos[-1], "file_id", None) == file_id:
                    return await message.edit_caption(caption=text, reply_markup=reply_markup, parse_mode="HTML")
                return await message.edit_media(
                    media=InputMediaPhoto(media=file_id, caption=text, parse_mode="HTML"),
                    reply_markup=reply_markup)
            if not file_id and getattr(message, "text", None) is not None:
                return await message.edit_text(text, reply_markup=reply_markup, parse_mode="HTML")
        except (TimedOut, RetryAfter):
            raise
        except TelegramError as exc:
            if isinstance(exc, BadRequest) and "message is not modified" in str(exc).lower():
                return message
            logger.info("Replacing unavailable menu type=%s", banner_type)
    sent = await _send(context.bot, chat_id, file_id, text, reply_markup)
    if edit and message and getattr(message, "edit_reply_markup", None):
        try:
            await message.edit_reply_markup(reply_markup=None)
        except TelegramError:
            logger.debug("Old menu unavailable")
    return sent


async def send_page(bot_client, chat_id, banner_type, text, reply_markup=None):
    return await _send(bot_client, chat_id, get_banner(banner_type), text, reply_markup)


async def setbanner_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or context.args[0].lower() not in BANNER_TYPES:
        await update.effective_message.reply_text(
            "Format: /setbanner <welcome|profile|fileshare|history|support|district|listvip|bulkvip|checkout|filter|cart|preview|search|categories|restock|payment>"
        )
        return
    banner_type = context.args[0].lower()
    context.user_data["sin_pending_banner"] = {
        "banner_type": banner_type, "product_id": 0,
    }
    await update.effective_message.reply_text(
        f"Kirim satu foto untuk banner {BANNER_TYPES[banner_type]}. "
        "Banner lama tetap aktif sampai foto baru berhasil disimpan."
    )


async def setproductbanner_command(update, context):
    import bot

    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if (
        len(context.args) != 1
        or not context.args[0].isascii()
        or not context.args[0].isdigit()
        or len(context.args[0]) > 18
    ):
        await update.effective_message.reply_text("Format: /setproductbanner <PRODUCT_ID>")
        return
    import sin_district

    product_id = int(context.args[0])
    product = sin_district.get_product(product_id)
    if not product:
        await update.effective_message.reply_text("PRODUCT_ID tidak ditemukan di database SIN DISTRICT.")
        return
    context.user_data["sin_pending_banner"] = {
        "banner_type": "product",
        "product_id": product_id,
    }
    await update.effective_message.reply_text(
        f"Kirim satu foto sampel untuk produk #{product_id} — {product['name']}. "
        "Foto lama tidak akan dihapus sebelum foto baru berhasil disimpan."
    )


async def receive_banner_photo(update, context):
    pending = context.user_data.get("sin_pending_banner")
    if not pending:
        return False
    import bot

    if not bot.is_admin(update):
        context.user_data.pop("sin_pending_banner", None)
        return False
    message = update.effective_message
    if not message or not message.photo:
        await message.reply_text("Format tidak valid. Kirim foto Telegram, bukan dokumen atau video.")
        return True
    photo = message.photo[-1]
    if pending["banner_type"] == "product":
        import district_admin

        context.user_data.pop("sin_pending_banner", None)
        await district_admin.propose(
            update,
            context,
            "storebanner",
            dict(target="product", id=pending["product_id"], file_id=photo.file_id),
        )
        return True
    try:
        save_banner(pending["banner_type"], photo.file_id, update.effective_user.id)
    except sqlite3.Error:
        logger.exception("Could not save SIN banner")
        await message.reply_text("Gagal menyimpan banner. Banner sebelumnya tetap dipertahankan.")
        return True
    context.user_data.pop("sin_pending_banner", None)
    await message.reply_text(
        f"Banner {BANNER_TYPES[pending['banner_type']]} berhasil diperbarui dan tersimpan."
    )
    return True


async def bannerlist_command(update, context):
    import bot

    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    page = _page(context)
    rows = list_banners(page)
    if not rows:
        await update.effective_message.reply_text("Belum ada banner yang dikonfigurasi.")
        return
    lines = []
    for row in rows[:12]:
        label = (
            f"{row['banner_type']} #{row['product_id']}"
            if row["product_id"]
            else BANNER_TYPES.get(row["banner_type"], row["banner_type"])
        )
        lines.append(
            f"• {html.escape(label)} | admin <code>{row['updated_by']}</code> | {timestamp(row['updated_at'])}"
        )
    if len(rows) > 12:
        lines.append(f"Lanjut dengan /bannerlist {page + 1}")
    await update.effective_message.reply_text("<b>DAFTAR BANNER</b>\n" + "\n".join(lines), parse_mode="HTML")


async def deletebanner_command(update, context):
    import bot

    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or context.args[0].lower() not in BANNER_TYPES:
        await update.effective_message.reply_text(
            "Format: /deletebanner <welcome|profile|fileshare|history|support|district|listvip|bulkvip|checkout|filter|cart|preview|search|categories|restock|payment>"
        )
        return
    banner_type = context.args[0].lower()
    deleted = delete_banner(banner_type)
    await update.effective_message.reply_text(
        f"Banner {BANNER_TYPES[banner_type]} dihapus." if deleted else "Banner tersebut belum dikonfigurasi."
    )


async def deleteproductbanner_command(update, context):
    import bot

    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if (
        len(context.args) != 1
        or not context.args[0].isascii()
        or not context.args[0].isdigit()
        or len(context.args[0]) > 18
    ):
        await update.effective_message.reply_text("Format: /deleteproductbanner <PRODUCT_ID>")
        return
    product_id = int(context.args[0])
    import district_admin

    await district_admin.propose(
        update, context, "storebanner", dict(target="product", id=product_id, file_id=None)
    )


async def productbanners_command(update, context):
    import bot

    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    page = _page(context)
    rows = list_banners(page, samples=True)
    if not rows:
        await update.effective_message.reply_text("Belum ada banner produk.")
        return
    lines = []
    for row in rows[:12]:
        name = row["name"] or "Produk tidak aktif/tidak ditemukan"
        lines.append(f"• #{row['product_id']} — {html.escape(name)}")
    if len(rows) > 12:
        lines.append(f"Lanjut dengan /productbanners {page + 1}")
    await update.effective_message.reply_text("<b>BANNER PRODUK</b>\n" + "\n".join(lines), parse_mode="HTML")


def register(app):
    """Register banner management commands."""
    init_db()
    app.add_handler(CommandHandler("setbanner", setbanner_command))
    app.add_handler(CommandHandler("bannerlist", bannerlist_command))
    app.add_handler(CommandHandler("deletebanner", deletebanner_command))
    app.add_handler(CommandHandler("setproductbanner", setproductbanner_command))
    app.add_handler(CommandHandler("deleteproductbanner", deleteproductbanner_command))
    app.add_handler(CommandHandler("productbanners", productbanners_command))
