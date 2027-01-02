"""Automatic, idempotent SIN DISTRICT payment testimonials for Telegram."""
import html
import logging
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardMarkup
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.constants import ParseMode
from telegram.error import NetworkError, TelegramError
from telegram.ext import CommandHandler, CallbackQueryHandler

import sin_fileshare_db as db
from payment import store as payment_store

logger = logging.getLogger("sin-district-testimonials")
CHANNEL_SETTING = "district_testimonial_channel_id"


def configured_channel_id():
    """Prefer deployment configuration; retain the admin-set DB value as fallback."""
    environment_value = os.getenv("CH_TESTIMONIAL", "").strip()
    if environment_value:
        return environment_value
    configured = db.get_setting(CHANNEL_SETTING)
    return str(configured).strip() if configured is not None else ""


JAKARTA = ZoneInfo("Asia/Jakarta")


def init_db():
    with db.connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS district_testimonial_publications (
            order_ref TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'PENDING',
            telegram_message_id INTEGER,
            channel_id TEXT,
            published_at TEXT,
            last_error TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")


def get_publication(order_ref):
    with db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM district_testimonial_publications WHERE order_ref=?",
            (str(order_ref),),
        ).fetchone()
    return dict(row) if row else None


def _timestamp(value):
    if not value:
        dt = datetime.now(timezone.utc)
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            dt = datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(JAKARTA).strftime("%d-%m-%Y %H:%M WIB")


def _rupiah(value):
    return f"Rp{int(value):,}".replace(",", ".")


def build_testimonial(order, payment, user):
    """Build the public receipt-style post using verified order/payment data."""
    items = order.get("items") or []
    if not items:
        raise ValueError("Order tidak memiliki item produk.")

    product_lines = "\n".join(
        f"• {html.escape(str(item['product_name']))}"
        + (f" × {int(item.get('quantity') or 1)}" if int(item.get("quantity") or 1) > 1 else "")
        for item in items
    )
    total_quantity = sum(int(item.get("quantity") or 1) for item in items)
    payment_method = html.escape(str(payment.get("provider") or "QRIS").upper())
    receipt_lines = (
        f"Produk         : {product_lines}\n"
        f"Jumlah Produk  : {total_quantity}\n"
        f"Order ID       : {html.escape(str(order['order_ref']))}\n"
        f"Total          : {_rupiah(payment['amount'])}\n"
        f"Metode         : {payment_method}"
    )
    return (
        "<b>TESTIMONI ORDER SIN DISTRICT</b>\n"
        "🟩 <b>Pembayaran diterima</b>\n"
        "📝 <b>Detail Pembayaran</b>\n"
        "<pre>" + receipt_lines + "</pre>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Terima kasih sudah order layanan\n"
        "<b>Pengen Order Cepat?</b>\n"
        "<b>𝗢𝗿𝗱𝗲𝗿 𝗸𝗹𝗶𝗰𝗸 𝘁𝗼𝗺𝗯𝗼𝗹 𝗱𝗶 𝗯𝗮𝘄𝗮𝗵</b>"
    )


async def publish_testimonial(application, order_ref):
    """Publish one verified-paid order. A DB claim prevents concurrent duplicates."""
    init_db()
    import sin_district

    order = sin_district.get_order(order_ref)
    payment = payment_store.get_payment_by_ref(order_ref)
    if not order or not payment:
        logger.info("[TESTIMONIAL] Skipped: order/payment record missing order_ref=%s", order_ref)
        return False
    if str(payment.get("status", "")).lower() != "paid":
        logger.info("[TESTIMONIAL] Skipped: payment is not PAID order_ref=%s status=%s",
                    order_ref, payment.get("status"))
        return False
    # Payment status is stored first, then mark_paid moves the district order
    # into preparing. Only post-payment states are eligible for publication.
    eligible_order_states = {"paid", "preparing", "delivering", "delivery_failed", "completed"}
    if order.get("status") not in eligible_order_states:
        logger.warning("[TESTIMONIAL] Skipped: order is not in a successful state order_ref=%s status=%s",
                       order_ref, order.get("status"))
        return False
    logger.info("[TESTIMONIAL] TRIGGERED order_id=%s", order_ref)
    logger.info("[TESTIMONIAL] PAYMENT_STATUS=PAID order_id=%s", order_ref)
    logger.info("[TESTIMONIAL] Preparing testimonial order_ref=%s", order_ref)
    channel_id = configured_channel_id()
    if not channel_id:
        logger.error("[TESTIMONIAL] CHANNEL_ID_NOT_CONFIGURED order_id=%s", order_ref)
        with db.connection() as conn:
            inserted = conn.execute(
                """INSERT OR IGNORE INTO district_testimonial_publications(
                       order_ref,status,last_error
                   ) VALUES(?,'PENDING','Channel testimoni belum dikonfigurasi')""",
                (str(order_ref),),
            ).rowcount
        logger.warning("[TESTIMONIAL] CH_TESTIMONIAL is not configured; order remains pending order_ref=%s",
                       order_ref)
        if inserted:
            await _notify_admins(
                application,
                f"⚠️ Pembayaran SIN DISTRICT {order_ref} sudah PAID, tetapi channel testimoni belum diatur. Gunakan /settestichannel lalu /retrytestimoni {order_ref}.",
            )
        return False

    if not channel_id.lstrip("-").isdigit():
        error = "CH_TESTIMONIAL harus berupa numeric Telegram channel ID"
        logger.error("[TESTIMONIAL] Invalid target channel configuration order_ref=%s", order_ref)
        with db.connection() as conn:
            conn.execute(
                """INSERT INTO district_testimonial_publications(order_ref,status,channel_id,last_error)
                   VALUES(?,'FAILED',?,?)
                   ON CONFLICT(order_ref) DO UPDATE SET status='FAILED',
                     channel_id=excluded.channel_id,last_error=excluded.last_error,
                     updated_at=CURRENT_TIMESTAMP
                   WHERE district_testimonial_publications.telegram_message_id IS NULL""",
                (str(order_ref), str(channel_id), error),
            )
        return False

    logger.info("[TESTIMONIAL] CHANNEL_ID_CONFIGURED channel_id=%s", channel_id)
    logger.info("[TESTIMONIAL] Sending to channel_id=%s", channel_id)
    with db.connection() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO district_testimonial_publications(order_ref,status,channel_id)
               VALUES(?,'PENDING',?)""",
            (str(order_ref), str(channel_id)),
        )
        row = conn.execute(
            "SELECT * FROM district_testimonial_publications WHERE order_ref=?",
            (str(order_ref),),
        ).fetchone()
        if not row or row["status"] == "PUBLISHED" or row["telegram_message_id"]:
            logger.info("[TESTIMONIAL] DUPLICATE_SKIPPED order_id=%s", order_ref)
            return row is not None and row["status"] == "PUBLISHED"
        if row["status"] == "SENDING":
            return False
        claimed = conn.execute(
            """UPDATE district_testimonial_publications
               SET status='SENDING',channel_id=?,attempts=attempts+1,
                   last_error=NULL,updated_at=CURRENT_TIMESTAMP
               WHERE order_ref=? AND status IN ('PENDING','FAILED','PENDING_RETRY')
                 AND telegram_message_id IS NULL""",
            (str(channel_id), str(order_ref)),
        ).rowcount
        if not claimed:
            return False

    logger.info("[TESTIMONIAL] SENDING order_id=%s channel_id=%s", order_ref, channel_id)
    try:
        user = db.get_user(order["user_id"]) or {}
        message = build_testimonial(order, payment, user)
        # Resolve the real Telegram bot identity before creating its deep link.
        get_me = getattr(application.bot, "get_me", None)
        if callable(get_me):
            me = await get_me()
        else:
            # Lightweight adapters and test doubles may expose username
            # directly. PTB Bot instances use get_me() at runtime.
            me = application.bot
        username = getattr(me, "username", None)
        keyboard = (
            InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "🛍 ORDER SEKARANG",
                    url=f"https://t.me/{username}?start=order",
                )
            ]])
            if username else None
        )
        sent = await application.bot.send_message(
            chat_id=channel_id,
            text=message,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=keyboard,
        )
        # Telegram's successful Message response is the delivery evidence.
        # Validate both the returned destination and message ID before marking
        # the separate testimonial-delivery record as PUBLISHED.
        logger.info("[TESTIMONIAL] TELEGRAM_API_SUCCESS order_id=%s", order_ref)
        sent_chat_id = getattr(getattr(sent, "chat", None), "id", None)
        sent_message_id = getattr(sent, "message_id", None)
        if not sent_message_id or sent_chat_id is None:
            raise RuntimeError("Telegram send_message returned no verifiable chat/message ID")
        if str(sent_chat_id) != str(channel_id):
            raise RuntimeError(
                f"Telegram response chat ID mismatch: expected {channel_id}, got {sent_chat_id}"
            )
    except NetworkError as exc:
        # A timeout can occur after Telegram accepted the message. Do not retry
        # automatically because that could create a duplicate public post.
        with db.connection() as conn:
            conn.execute(
                """UPDATE district_testimonial_publications
                   SET status='UNKNOWN',last_error=?,updated_at=CURRENT_TIMESTAMP
                   WHERE order_ref=? AND status='SENDING'""",
                (str(exc)[:1000], str(order_ref)),
            )
        logger.exception("[TESTIMONIAL] DELIVERY_FAILED error=%s order_id=%s (result UNKNOWN; do not retry blindly)",
                         str(exc), order_ref)
        await _notify_admins(
            application,
            f"⚠️ Status publikasi testimoni {order_ref} tidak pasti karena gangguan jaringan. Periksa channel terlebih dahulu; jangan retry sebelum memastikan pesan belum terkirim.",
        )
        return False
    except Exception as exc:
        with db.connection() as conn:
            conn.execute(
                """UPDATE district_testimonial_publications
                   SET status='FAILED',last_error=?,updated_at=CURRENT_TIMESTAMP
                   WHERE order_ref=? AND status='SENDING'""",
                (str(exc)[:1000], str(order_ref)),
            )
        logger.exception("[TESTIMONIAL] DELIVERY_FAILED error=%s order_id=%s", str(exc), order_ref)
        await _notify_admins(application, f"⚠️ Testimoni SIN DISTRICT gagal dipublikasikan untuk order {order_ref}. Gunakan /retrytestimoni {order_ref}.")
        return False

    logger.info("[TESTIMONIAL] DELIVERED order_id=%s message_id=%s",
                order_ref, sent_message_id)
    with db.connection() as conn:
        conn.execute(
            """UPDATE district_testimonial_publications
               SET status='PUBLISHED',telegram_message_id=?,channel_id=?,
                   published_at=CURRENT_TIMESTAMP,last_error=NULL,
                   updated_at=CURRENT_TIMESTAMP
               WHERE order_ref=? AND status='SENDING' AND telegram_message_id IS NULL""",
            (int(sent_message_id), str(channel_id), str(order_ref)),
        )
    return True


async def _notify_admins(application, message):
    try:
        import bot
        for admin_id in bot.ADMIN_IDS:
            try:
                await application.bot.send_message(chat_id=admin_id, text=message)
            except TelegramError:
                logger.warning("Could not notify testimonial admin %s", admin_id)
    except Exception:
        logger.exception("Could not dispatch testimonial admin notification")


def _admin(update):
    import bot
    return bot.is_admin(update)


async def set_testimonial_channel(update, context):
    if not _admin(update):
        return
    if not context.args or not context.args[0].lstrip("-").isdigit():
        await update.effective_message.reply_text("Format: /settestichannel <CHANNEL_ID>")
        return
    chat_id = context.args[0]
    try:
        chat = await context.bot.get_chat(chat_id)
        member = await context.bot.get_chat_member(chat.id, context.bot.id)
        status = getattr(member, "status", "")
        if status not in {"administrator", "creator"}:
            raise ValueError("Bot harus menjadi admin channel.")
        if status != "creator" and not getattr(member, "can_post_messages", False):
            raise ValueError("Bot belum memiliki izin mengirim pesan (can_post_messages).")
        db.set_setting(CHANNEL_SETTING, str(chat.id))
        await update.effective_message.reply_text(
            f"✅ Channel testimoni disimpan.\nNama: {html.escape(chat.title or str(chat.id))}\nID: <code>{chat.id}</code>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ Channel tidak dapat digunakan: {html.escape(str(exc))}")


async def test_testimonial_channel(update, context):
    if not _admin(update):
        return
    channel_id = configured_channel_id()
    if not channel_id:
        await update.effective_message.reply_text("Channel testimoni belum dikonfigurasi.")
        return
    try:
        chat = await context.bot.get_chat(channel_id)
        member = await context.bot.get_chat_member(chat.id, context.bot.id)
        status = getattr(member, "status", "")
        can_post = status == "creator" or (
            status == "administrator" and bool(getattr(member, "can_post_messages", False))
        )
        await update.effective_message.reply_text(
            f"Channel: {html.escape(chat.title or 'Channel')}\n"
            f"ID: <code>{chat.id}</code>\n"
            f"Status bot: {html.escape(str(status))}\n"
            f"Izin publikasi: {'✅ Aktif' if can_post else '❌ Tidak ada'}",
            parse_mode=ParseMode.HTML,
        )
    except TelegramError as exc:
        await update.effective_message.reply_text(f"❌ Channel tidak dapat diakses: {html.escape(str(exc))}")


async def send_testimonial_sample(update, context):
    if not _admin(update):
        return
    channel_id = configured_channel_id()
    if not channel_id:
        await update.effective_message.reply_text("Atur channel terlebih dahulu dengan /settestichannel.")
        return
    sample = (
        "<b>🔔 TESTIMONI TRANSAKSI — SIN DISTRICT (CONTOH)</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "🗓 Tanggal: 02-12-2026 23:21 WIB\n"
        "👤 Buyer: Contoh Pembeli\n"
        "🆔 ID Buyer: <code>0000000000</code>\n"
        "📨 Username: @contoh\n"
        "🛍 Produk: VIP CONTOH\n"
        "📦 Jumlah Produk: 1\n"
        "🧾 Order ID: <code>CONTOH-BUKAN-TRANSAKSI</code>\n"
        "💰 Total: Rp20.000\n"
        "🏦 Metode: QRIS\n\n"
        "<i>Pesan demonstrasi. Bukan transaksi nyata.</i>"
    )
    try:
        sent = await context.bot.send_message(
            chat_id=channel_id, text=sample, parse_mode=ParseMode.HTML
        )
        await update.effective_message.reply_text(f"✅ Contoh testimoni terkirim. Message ID: {sent.message_id}")
    except TelegramError as exc:
        await update.effective_message.reply_text(f"❌ Gagal mengirim contoh: {html.escape(str(exc))}")


async def delete_testimonial_channel(update, context):
    if not _admin(update):
        return
    if not configured_channel_id():
        await update.effective_message.reply_text("Channel testimoni belum dikonfigurasi.")
        return
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("YA, HAPUS", callback_data="district_testimonial_channel:confirm", style="danger"),
        InlineKeyboardButton("BATAL", callback_data="district_testimonial_channel:cancel", style="primary"),
    ]])
    await update.effective_message.reply_text(
        "Yakin ingin menghapus konfigurasi channel testimoni?",
        reply_markup=keyboard,
    )


async def testimonial_channel_confirmation(update, context):
    query = update.callback_query
    if not _admin(update):
        await query.answer("Khusus admin.", show_alert=True)
        return
    if query.data.endswith(":confirm"):
        db.set_setting(CHANNEL_SETTING, "")
        await query.edit_message_text("✅ Konfigurasi channel testimoni dihapus.")
    else:
        await query.edit_message_text("Penghapusan dibatalkan.")
    await query.answer()


async def retry_testimonial(update, context):
    if not _admin(update):
        return
    if not context.args:
        await update.effective_message.reply_text("Format: /retrytestimoni <ORDER_ID>")
        return
    import sin_district
    order_ref = context.args[0]
    order = sin_district.get_order(order_ref)
    payment = payment_store.get_payment_by_ref(order_ref)
    if not order or not payment:
        await update.effective_message.reply_text("Order atau data pembayaran tidak ditemukan.")
        return
    if str(payment.get("status", "")).lower() != "paid":
        await update.effective_message.reply_text("Ditolak: pembayaran belum berstatus PAID terverifikasi.")
        return
    existing = get_publication(order_ref)
    if existing and (existing["status"] == "PUBLISHED" or existing["telegram_message_id"]):
        await update.effective_message.reply_text("Testimoni order ini sudah dipublikasikan. Tidak ada postingan baru dibuat.")
        return
    if existing and existing["status"] in {"UNKNOWN", "SENDING"}:
        await update.effective_message.reply_text(
            "Status pengiriman belum dapat dipastikan. Periksa channel terlebih dahulu; retry otomatis diblokir untuk mencegah postingan ganda."
        )
        return
    if order["status"] in {"cancelled", "expired", "payment_failed", "creating_payment", "awaiting_payment"}:
        await update.effective_message.reply_text("Status order tidak memenuhi syarat publikasi.")
        return
    success = await publish_testimonial(context.application, order_ref)
    latest = get_publication(order_ref)
    if success:
        await update.effective_message.reply_text("✅ Testimoni berhasil dipublikasikan.")
    else:
        status = latest["status"] if latest else "PENDING"
        await update.effective_message.reply_text(f"Publikasi belum berhasil. Status: {status}. Periksa izin channel atau coba lagi.")


def register(app):
    init_db()
    app.add_handler(CommandHandler("settestichannel", set_testimonial_channel))
    app.add_handler(CommandHandler("testichannel", test_testimonial_channel))
    app.add_handler(CommandHandler("testimoni", send_testimonial_sample))
    app.add_handler(CommandHandler("deltestichannel", delete_testimonial_channel))
    app.add_handler(CommandHandler("retrytestimoni", retry_testimonial))
    app.add_handler(CallbackQueryHandler(
        testimonial_channel_confirmation,
        pattern=r"^district_testimonial_channel:(?:confirm|cancel)$",
    ))


def list_retryable_publications(limit=20):
    if not configured_channel_id():
        return []
    with db.connection() as conn:
        return [
            dict(row) for row in conn.execute(
                """SELECT order_ref FROM district_testimonial_publications
                   WHERE attempts < 10
                     AND (
                       (status='FAILED' AND datetime(updated_at) <= datetime('now','-60 seconds'))
                       OR (status='PENDING' AND channel_id IS NULL)
                     )
                   ORDER BY updated_at LIMIT ?""",
                (int(limit),),
            ).fetchall()
        ]
