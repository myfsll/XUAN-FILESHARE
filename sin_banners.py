"""Persistent Telegram banner management for SIN DISTRICT and XUAN-FILESHARE."""
import logging

from telegram import InlineKeyboardMarkup, InputMediaPhoto
from telegram.error import TelegramError
from telegram.ext import CommandHandler

import sin_fileshare_db as db

logger = logging.getLogger("sin-banners")
BANNER_TYPES = {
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
    init_db()
    with db.connection() as conn:
        row = conn.execute(
            "SELECT file_id FROM sin_banners WHERE banner_type=? AND product_id=?",
            (str(banner_type), int(product_id or 0)),
        ).fetchone()
    return row["file_id"] if row else None


def save_banner(banner_type, file_id, admin_id, product_id=None):
    if not file_id:
        raise ValueError("Telegram file_id kosong.")
    init_db()
    with db.connection() as conn:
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


def list_banners():
    init_db()
    with db.connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT banner_type,product_id,updated_by,updated_at FROM sin_banners ORDER BY banner_type,product_id"
        ).fetchall()]


async def _send_banner_page(bot_client, chat_id, file_id, text, reply_markup=None):
    """Send a banner even when page text exceeds Telegram's 1024-char caption limit."""
    if len(text) <= 1024:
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


async def render_page(target, context, banner_type, text, reply_markup=None, edit=False, product_id=None):
    """Render text/photo without trying to change a message's media type in-place."""
    query = getattr(target, "callback_query", None)
    message = query.message if query else getattr(target, "effective_message", None)
    chat_id = getattr(message, "chat_id", None) if message else None
    if chat_id is None:
        chat_id = target.effective_chat.id
    file_id = get_banner(banner_type, product_id)
    if edit and query and message:
        if file_id and getattr(message, "photo", None):
            try:
                return await message.edit_media(
                    media=InputMediaPhoto(media=file_id, caption=text, parse_mode="HTML"),
                    reply_markup=reply_markup,
                )
            except TelegramError:
                logger.info("Could not replace existing banner media; trying a replacement", exc_info=True)
        elif not file_id:
            try:
                if message.text is not None:
                    return await message.edit_text(
                        text, reply_markup=reply_markup, parse_mode="HTML"
                    )
                if message.caption is not None or message.photo:
                    return await message.edit_caption(
                        caption=text, reply_markup=reply_markup, parse_mode="HTML"
                    )
            except TelegramError:
                logger.info("Could not edit previous menu message; sending a text fallback", exc_info=True)
        if file_id:
            try:
                sent = await _send_banner_page(
                    context.bot, chat_id, file_id, text, reply_markup
                )
                try:
                    await message.delete()
                except TelegramError:
                    logger.info("Could not remove previous menu message %s", message.message_id)
                return sent
            except TelegramError:
                logger.exception("Banner photo send failed for %s; falling back to text", banner_type)
        try:
            sent = await context.bot.send_message(
                chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="HTML"
            )
            try:
                await message.delete()
            except TelegramError:
                logger.info("Could not remove previous menu message %s", message.message_id)
            return sent
        except TelegramError:
            logger.exception("Text fallback failed for menu %s", banner_type)
            raise

    if file_id:
        try:
            return await _send_banner_page(
                context.bot, chat_id, file_id, text, reply_markup
            )
        except TelegramError:
            logger.exception("Banner photo send failed for %s; falling back to text", banner_type)
    if message:
        return await message.reply_text(text, reply_markup=reply_markup, parse_mode="HTML")
    return await context.bot.send_message(
        chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="HTML"
    )


async def send_page(bot_client, chat_id, banner_type, text, reply_markup=None):
    file_id = get_banner(banner_type)
    if file_id:
        try:
            return await bot_client.send_photo(
                chat_id=chat_id, photo=file_id, caption=text,
                reply_markup=reply_markup, parse_mode="HTML",
            )
        except TelegramError:
            logger.exception("Banner photo send failed for %s; sending text menu", banner_type)
    return await bot_client.send_message(
        chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="HTML"
    )


async def setbanner_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or context.args[0].lower() not in BANNER_TYPES:
        await update.effective_message.reply_text(
            "Format: /setbanner <district|listvip|bulkvip>"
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
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /setproductbanner <PRODUCT_ID>")
        return
    import sin_district
    product_id = int(context.args[0])
    product = sin_district.get_product(product_id)
    if not product:
        await update.effective_message.reply_text("PRODUCT_ID tidak ditemukan di database SIN DISTRICT.")
        return
    context.user_data["sin_pending_banner"] = {
        "banner_type": "product", "product_id": product_id,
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
    previous_product_banner = None
    if pending["banner_type"] == "product":
        previous_product_banner = get_banner("product", pending.get("product_id", 0))
    try:
        save_banner(
            pending["banner_type"], photo.file_id, update.effective_user.id,
            pending.get("product_id", 0),
        )
        if pending["banner_type"] == "product":
            import sin_product_admin
            try:
                sin_product_admin.audit_product_banner(
                    update.effective_user.id, pending.get("product_id", 0),
                    had_previous=bool(previous_product_banner),
                )
            except Exception:
                logger.exception("Product banner saved but audit logging failed")
    except Exception as exc:
        logger.exception("Could not save SIN banner")
        if pending["banner_type"] == "product":
            try:
                import sin_product_admin
                sin_product_admin.audit_product_banner_failure(
                    update.effective_user.id, pending.get("product_id", 0), exc
                )
            except Exception:
                logger.exception("Could not record failed product-banner update")
        await message.reply_text("Gagal menyimpan banner. Banner sebelumnya tetap dipertahankan.")
        return True
    context.user_data.pop("sin_pending_banner", None)
    label = (
        f"Produk #{pending['product_id']}" if pending["banner_type"] == "product"
        else BANNER_TYPES[pending["banner_type"]]
    )
    await message.reply_text(f"Banner {label} berhasil diperbarui dan tersimpan.")
    return True


async def bannerlist_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    rows = list_banners()
    if not rows:
        await update.effective_message.reply_text("Belum ada banner yang dikonfigurasi.")
        return
    lines = []
    for row in rows:
        label = (
            f"Produk #{row['product_id']}" if row["banner_type"] == "product"
            else BANNER_TYPES.get(row["banner_type"], row["banner_type"])
        )
        lines.append(f"• {label} | admin {row['updated_by']} | {row['updated_at']}")
    await update.effective_message.reply_text("<b>DAFTAR BANNER</b>\n" + "\n".join(lines), parse_mode="HTML")


async def deletebanner_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or context.args[0].lower() not in BANNER_TYPES:
        await update.effective_message.reply_text("Format: /deletebanner <district|listvip|bulkvip>")
        return
    banner_type = context.args[0].lower()
    deleted = delete_banner(banner_type)
    await update.effective_message.reply_text(
        f"Banner {BANNER_TYPES[banner_type]} dihapus." if deleted
        else "Banner tersebut belum dikonfigurasi."
    )


async def deleteproductbanner_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /deleteproductbanner <PRODUCT_ID>")
        return
    product_id = int(context.args[0])
    deleted = delete_banner("product", product_id)
    await update.effective_message.reply_text(
        f"Banner produk #{product_id} dihapus." if deleted
        else "Banner produk tersebut belum dikonfigurasi."
    )


async def productbanners_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    import sin_district
    rows = [r for r in list_banners() if r["banner_type"] == "product"]
    if not rows:
        await update.effective_message.reply_text("Belum ada banner produk.")
        return
    lines = []
    for row in rows:
        product = sin_district.get_product(row["product_id"])
        name = product["name"] if product else "Produk tidak aktif/tidak ditemukan"
        lines.append(f"• #{row['product_id']} — {name}")
    await update.effective_message.reply_text("<b>BANNER PRODUK</b>\n" + "\n".join(lines), parse_mode="HTML")


def register(app):
    init_db()
    app.add_handler(CommandHandler("setbanner", setbanner_command))
    app.add_handler(CommandHandler("bannerlist", bannerlist_command))
    app.add_handler(CommandHandler("deletebanner", deletebanner_command))
    app.add_handler(CommandHandler("setproductbanner", setproductbanner_command))
    app.add_handler(CommandHandler("deleteproductbanner", deleteproductbanner_command))
    app.add_handler(CommandHandler("productbanners", productbanners_command))

    """Render text/photo without trying to change a message's media type in-place."""
    query = getattr(target, "callback_query", None)
    message = query.message if query else getattr(target, "effective_message", None)
    chat_id = getattr(message, "chat_id", None) if message else None
    if chat_id is None:
        chat_id = target.effective_chat.id
    file_id = get_banner(banner_type, product_id)
    if edit and query and message:
        if file_id and getattr(message, "photo", None):
            try:
                return await message.edit_media(
                    media=InputMediaPhoto(media=file_id, caption=text, parse_mode="HTML"),
                    reply_markup=reply_markup,
                )
            except TelegramError:
                logger.info("Could not replace existing banner media; trying a replacement", exc_info=True)
        elif not file_id:
            try:
                if message.text is not None:
                    return await message.edit_text(
                        text, reply_markup=reply_markup, parse_mode="HTML"
                    )
                if message.caption is not None or message.photo:
                    return await message.edit_caption(
                        caption=text, reply_markup=reply_markup, parse_mode="HTML"
                    )
            except TelegramError:
                logger.info("Could not edit previous menu message; sending a text fallback", exc_info=True)
        if file_id:
            try:
                sent = await context.bot.send_photo(
                    chat_id=chat_id, photo=file_id, caption=text,
                    reply_markup=reply_markup, parse_mode="HTML",
                )
                try:
                    await message.delete()
                except TelegramError:
                    logger.info("Could not remove previous menu message %s", message.message_id)
                return sent
            except TelegramError:
                logger.exception("Banner photo send failed for %s; falling back to text", banner_type)
        try:
            sent = await context.bot.send_message(
                chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="HTML"
            )
            try:
                await message.delete()
            except TelegramError:
                logger.info("Could not remove previous menu message %s", message.message_id)
            return sent
        except TelegramError:
            logger.exception("Text fallback failed for menu %s", banner_type)
            raise

    if file_id:
        try:
            return await context.bot.send_photo(
                chat_id=chat_id, photo=file_id, caption=text,
                reply_markup=reply_markup, parse_mode="HTML",
            )
        except TelegramError:
            logger.exception("Banner photo send failed for %s; falling back to text", banner_type)
    if message:
        return await message.reply_text(text, reply_markup=reply_markup, parse_mode="HTML")
    return await context.bot.send_message(
        chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="HTML"
    )


async def send_page(bot_client, chat_id, banner_type, text, reply_markup=None):
    file_id = get_banner(banner_type)
    if file_id:
        try:
            return await bot_client.send_photo(
                chat_id=chat_id, photo=file_id, caption=text,
                reply_markup=reply_markup, parse_mode="HTML",
            )
        except TelegramError:
            logger.exception("Banner photo send failed for %s; sending text menu", banner_type)
    return await bot_client.send_message(
        chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="HTML"
    )


async def setbanner_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or context.args[0].lower() not in BANNER_TYPES:
        await update.effective_message.reply_text(
            "Format: /setbanner <welcome|district|listvip|bulkvip>"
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
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /setproductbanner <PRODUCT_ID>")
        return
    import sin_district
    product_id = int(context.args[0])
    product = sin_district.get_product(product_id)
    if not product:
        await update.effective_message.reply_text("PRODUCT_ID tidak ditemukan di database SIN DISTRICT.")
        return
    context.user_data["sin_pending_banner"] = {
        "banner_type": "product", "product_id": product_id,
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
    previous_product_banner = None
    if pending["banner_type"] == "product":
        previous_product_banner = get_banner("product", pending.get("product_id", 0))
    try:
        save_banner(
            pending["banner_type"], photo.file_id, update.effective_user.id,
            pending.get("product_id", 0),
        )
        if pending["banner_type"] == "product":
            import sin_product_admin
            try:
                sin_product_admin.audit_product_banner(
                    update.effective_user.id, pending.get("product_id", 0),
                    had_previous=bool(previous_product_banner),
                )
            except Exception:
                logger.exception("Product banner saved but audit logging failed")
    except Exception as exc:
        logger.exception("Could not save SIN banner")
        if pending["banner_type"] == "product":
            try:
                import sin_product_admin
                sin_product_admin.audit_product_banner_failure(
                    update.effective_user.id, pending.get("product_id", 0), exc
                )
            except Exception:
                logger.exception("Could not record failed product-banner update")
        await message.reply_text("Gagal menyimpan banner. Banner sebelumnya tetap dipertahankan.")
        return True
    context.user_data.pop("sin_pending_banner", None)
    label = (
        f"Produk #{pending['product_id']}" if pending["banner_type"] == "product"
        else BANNER_TYPES[pending["banner_type"]]
    )
    await message.reply_text(f"Banner {label} berhasil diperbarui dan tersimpan.")
    return True


async def bannerlist_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    rows = list_banners()
    if not rows:
        await update.effective_message.reply_text("Belum ada banner yang dikonfigurasi.")
        return
    lines = []
    for row in rows:
        label = (
            f"Produk #{row['product_id']}" if row["banner_type"] == "product"
            else BANNER_TYPES.get(row["banner_type"], row["banner_type"])
        )
        lines.append(f"• {label} | admin {row['updated_by']} | {row['updated_at']}")
    await update.effective_message.reply_text("<b>DAFTAR BANNER</b>\n" + "\n".join(lines), parse_mode="HTML")


async def deletebanner_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or context.args[0].lower() not in BANNER_TYPES:
        await update.effective_message.reply_text("Format: /deletebanner <welcome|district|listvip|bulkvip>")
        return
    banner_type = context.args[0].lower()
    deleted = delete_banner(banner_type)
    await update.effective_message.reply_text(
        f"Banner {BANNER_TYPES[banner_type]} dihapus." if deleted
        else "Banner tersebut belum dikonfigurasi."
    )


async def deleteproductbanner_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /deleteproductbanner <PRODUCT_ID>")
        return
    product_id = int(context.args[0])
    deleted = delete_banner("product", product_id)
    await update.effective_message.reply_text(
        f"Banner produk #{product_id} dihapus." if deleted
        else "Banner produk tersebut belum dikonfigurasi."
    )


async def productbanners_command(update, context):
    import bot
    if not bot.is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    import sin_district
    rows = [r for r in list_banners() if r["banner_type"] == "product"]
    if not rows:
        await update.effective_message.reply_text("Belum ada banner produk.")
        return
    lines = []
    for row in rows:
        product = sin_district.get_product(row["product_id"])
        name = product["name"] if product else "Produk tidak aktif/tidak ditemukan"
        lines.append(f"• #{row['product_id']} — {name}")
    await update.effective_message.reply_text("<b>BANNER PRODUK</b>\n" + "\n".join(lines), parse_mode="HTML")


def register(app):
    init_db()
    app.add_handler(CommandHandler("setbanner", setbanner_command))
    app.add_handler(CommandHandler("bannerlist", bannerlist_command))
    app.add_handler(CommandHandler("deletebanner", deletebanner_command))
    app.add_handler(CommandHandler("setproductbanner", setproductbanner_command))
    app.add_handler(CommandHandler("deleteproductbanner", deleteproductbanner_command))
    app.add_handler(CommandHandler("productbanners", productbanners_command))
