import asyncio
import logging
import os
import secrets
import sqlite3
from io import BytesIO

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
import sin_runtime
import sin_batch
import sin_media
import codex_fileshare
import share_commands
import share_store
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, TypeHandler,
    ContextTypes, MessageHandler, filters,
)

import sin_fileshare_db as storage
from payment.kipay import KipayError
from payment.factory import get_gateway
from payment import store as payment_store
from payment.webhook import start_webhook_server, stop_webhook_server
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



async def subscription_gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Gate every user entry point. Errors fail closed."""
    channels = storage.list_required_channels()
    if not channels:
        return True

    results = await check_all_subscriptions(
        context.bot, update.effective_user.id, channels
    )
    missing = [channel for channel, joined in results if not joined]
    unavailable = [channel for channel in missing if channel.get("_check_error")]

    if update.callback_query:
        # Rebuild this message using this Telegram user's fresh membership results.
        try:
            await update.callback_query.edit_message_reply_markup(
                reply_markup=subscription_keyboard(results)
            )
        except TelegramError:
            logger.exception("Could not refresh Force Subscribe keyboard")
        if missing:
            # Keep the Force Subscribe page in sync with the latest per-channel result.
            try:
                await update.callback_query.edit_message_text(
                    text=subscription_message(results),
                    reply_markup=subscription_keyboard(results),
                    parse_mode=ParseMode.HTML,
                )
            except TelegramError:
                logger.exception("Could not refresh Force Subscribe status text")
            if unavailable:
                alert = "Status beberapa channel gagal diperiksa. Coba lagi sebentar."
            else:
                names = ", ".join(channel["title"] for channel in missing[:4])
                alert = f"Belum bergabung: {names}"
            await update.callback_query.answer(alert, show_alert=True)
            return False
        return True

    if missing:
        if update.effective_message:
            await update.effective_message.reply_text(
                subscription_message(results),
                reply_markup=subscription_keyboard(results),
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
            "Format: /addchannel &lt;CHAT_ID&gt;\n"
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
        await update.message.reply_text("Format: /delchannel &lt;CHAT_ID&gt;")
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


# ================= CONTENT PROTECTION =================
async def setprotection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    if len(context.args) != 1 or context.args[0].lower() not in {"on", "off"}:
        await update.effective_message.reply_text(
            "Format: /setprotection <ON/OFF>\nContoh: /setprotection on"
        )
        return
    enabled = context.args[0].lower() == "on"
    storage.set_setting("protect_content", "ON" if enabled else "OFF")
    state = "AKTIF" if enabled else "NONAKTIF"
    await update.effective_message.reply_text(
        f"🔒 Perlindungan konten berhasil {state.lower()}. "
        "Pengaturan berlaku untuk pengiriman file berikutnya, termasuk file batch."
    )


async def protection_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.effective_message.reply_text("⛔ Khusus admin.")
        return
    enabled = storage.get_setting("protect_content", "OFF") == "ON"
    await update.effective_message.reply_text(
        "🔒 Perlindungan konten: " + ("AKTIF" if enabled else "NONAKTIF")
    )


# ================= /START =================
async def active_vips(bot_api, user_id):
    """Return one display name per verified VIP channel, in bounded batches."""
    from force_subscribe import is_user_subscribed
    with storage.connection() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='district_products'").fetchone():
            return [], 0
        rows = conn.execute("""SELECT chat_id, MIN(name) AS name FROM district_products
                               WHERE active=1 GROUP BY chat_id ORDER BY MIN(product_id)""").fetchall()

    names, failed = [], 0
    for index in range(0, len(rows), 4):
        chunk = rows[index:index+4]
        results = await asyncio.gather(*(is_user_subscribed(bot_api, user_id, row)
                                         for row in chunk), return_exceptions=True)
        for row, joined in zip(chunk, results):
            if isinstance(joined, BaseException):
                failed += 1
            elif joined:
                names.append(row["name"])
    return names, failed


async def _active_vip_count(bot_api, user_id):
    names, _ = await active_vips(bot_api, user_id)
    return len(names)


def _cashback_balance_for_user(user_id):
    """Read the existing wallet without creating a wallet for first-time users."""
    with storage.connection() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cashback_wallets'").fetchone():
            return 0
        row = conn.execute(
            "SELECT balance FROM cashback_wallets WHERE user_id=?",
            (int(user_id),),
        ).fetchone()
    return int(row["balance"]) if row else 0


async def welcome_context(api, user_id):
    if user_id is None:
        return {}
    names, failed = await active_vips(api, user_id)
    count = len(names)
    try:
        balance = _cashback_balance_for_user(user_id)
    except sqlite3.Error:
        logger.exception("Could not read cashback balance user_id=%s", user_id)
        balance = 0
    return {"vip_count": str(count), "cashback_balance": format(balance, ",").replace(",", "."),
            "unverified": failed}


async def send_start_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Always send a fresh main-menu message for /start; never edit an old menu."""
    import sin_district

    user = update.effective_user
    chat_id = update.effective_chat.id
    user_id = user.id if user else None
    import set_txt
    profile = await welcome_context(context.bot, user_id)
    keyboard = sin_district._main_keyboard(hub=True)

    logger.info("MAIN_MENU_SEND_ATTEMPT mode=new_message user_id=%s chat_id=%s", user_id, chat_id)
    try:
        sent = await set_txt.send_template_message(
            context.bot,
            chat_id=chat_id,
            key="welcome",
            user=user,
            context=profile,
            reply_markup=keyboard,
        )
    except Exception as exc:
        logger.exception(
            "MAIN_MENU_SEND_FAILED mode=new_message user_id=%s chat_id=%s exception=%s error=%s",
            user_id, chat_id, type(exc).__name__, str(exc),
        )
        raise

    message_id = sent.get("message_id") if isinstance(sent, dict) else getattr(sent, "message_id", None)
    if not message_id:
        logger.error(
            "MAIN_MENU_SEND_FAILED mode=new_message user_id=%s chat_id=%s exception=MissingMessage message=Telegram returned no message_id",
            user_id, chat_id,
        )
        raise RuntimeError("Telegram did not return a message_id for the new main menu")

    sin_district.save_menu_message(
        user_id, chat_id, message_id, bool(getattr(sent, "photo", None))
    )
    logger.info(
        "MAIN_MENU_SEND_SUCCESS mode=new_message user_id=%s chat_id=%s message_id=%s",
        user_id, chat_id, message_id,
    )
    logger.info(
        "MAIN_MENU_MESSAGE_ID_SAVED user_id=%s chat_id=%s message_id=%s",
        user_id, chat_id, message_id,
    )
    return sent


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id if update.effective_user else None
    chat_id = update.effective_chat.id if update.effective_chat else None
    logger.info("START_HANDLER_ENTERED user_id=%s chat_id=%s", user_id, chat_id)
    storage.register_user(update.effective_user)
    user_record = storage.get_user(update.effective_user.id)
    logger.info("USER_DATA_PROCESSED user_id=%s chat_id=%s", user_id, chat_id)
    if user_record and user_record["is_banned"]:
        await update.effective_message.reply_text("⛔ Akun kamu diblokir dari penggunaan bot.")
        return
    if storage.get_setting("maintenance", "OFF") == "ON" and not is_admin(update):
        await update.effective_message.reply_text("🛠 Bot sedang maintenance. Silakan coba lagi nanti.")
        return

    import sin_support
    sin_support.clear(update)
    # Only the most recent /start can be resumed after subscription.
    share_commands.clear(context)
    if context.args and context.args[0] != "order":
        share_commands.pending(context, context.args[0])
    if not await subscription_gate(update, context):
        return
    if await share_commands.proceed(update, context):
        return

    # Plain /start always sends a fresh main-menu message; no old ID is edited.
    await send_start_menu(update, context)


async def genlink(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Retrieve or create a managed link from a forwarded storage-channel post."""
    message = update.effective_message
    if not is_admin(update):
        return
    source = message.reply_to_message
    if not source:
        await message.reply_text(
            "Balas (Reply) pesan yang berasal dari channel storage dengan /genlink."
        )
        return
    origin = getattr(source, "forward_origin", None)
    source_chat_id = None
    source_message_id = None
    if origin is not None and getattr(origin, "type", None) == "channel":
        source_chat_id = getattr(getattr(origin, "chat", None), "id", None)
        source_message_id = getattr(origin, "message_id", None)
    if source_chat_id is None and getattr(source, "forward_from_chat", None):
        source_chat_id = source.forward_from_chat.id
        source_message_id = getattr(source, "forward_from_message_id", None)
    if str(source_chat_id) != str(CHANNEL_ID) or not source_message_id:
        await message.reply_text(
            "❌ Pesan harus diteruskan langsung dari channel storage yang dikonfigurasi."
        )
        return
    username = BOT_USERNAME
    if not username:
        me = await context.bot.get_me()
        username = me.username
    with storage.connection() as conn:
        previous = conn.execute("""SELECT code,kind FROM shared_files JOIN share_links USING(code)
            WHERE storage_chat_id=? AND storage_message_id=?""", (str(CHANNEL_ID),source_message_id)).fetchone()
    if previous and previous["kind"] == "item":
        return await message.reply_text("Gunakan tautan batch untuk item ini.")
    if previous:
        token = previous["code"]
    else:
        legacy = codex_fileshare.build_message_link(source_message_id, CHANNEL_ID)
        with storage.connection() as conn:
            known = conn.execute("SELECT 1 FROM share_links WHERE code=?", (legacy,)).fetchone()
        if known:
            token = legacy
        else:
            token = "f_" + secrets.token_urlsafe(18)
            storage.save_file(token, str(source_message_id), "copy", source.caption,
                              owner_id=update.effective_user.id, storage_message_id=source_message_id,
                              storage_chat_id=CHANNEL_ID)
    link = f"https://t.me/{username}?start={token}"
    await message.reply_text(
        "✅ <b>File Share Link Generated</b>\n\n"
        f"🔗 <b>Tautan pribadi</b>\n<code>{link}</code>",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


# ================= FILE UPLOAD =================
async def handle_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg:
        return

    # FileShare creation is intentionally private-chat only. Being an admin in
    # a group must never cause group media to be indexed or forwarded to storage.
    if update.effective_chat.type != "private":
        return
    # Match CodeXBotz's storage model: only configured admins may publish
    # source posts into the private storage channel and mint share links.
    if not is_admin(update):
        return

    media, file_type = sin_media.get_media(msg)
    if not media:
        return

    storage.register_user(update.effective_user)
    user_record = storage.get_user(update.effective_user.id)
    if user_record and user_record["is_banned"]:
        await msg.reply_text("⛔ Akun kamu diblokir dari penggunaan bot.")
        return
    if storage.get_setting("maintenance", "OFF") == "ON" and not is_admin(update):
        await msg.reply_text("🛠 Bot sedang maintenance.")
        return
    if context.user_data.get("sin_pending_banner"):
        import sin_banners
        if file_type == "photo" and await sin_banners.receive_banner_photo(update, context):
            return

    if context.user_data.get("sin_batch_upload") is not None:
        await sin_batch.capture(update, context, context.bot, subscription_gate, CHANNEL_ID)
        return

    if not await subscription_gate(update, context):
        return

    status = await msg.reply_text("⏳ Menyimpan file…")
    try:
        forwarded = await msg.forward(chat_id=CHANNEL_ID)
        stored_media, stored_type = sin_media.get_media(forwarded)
        if not stored_media:
            raise ValueError("Telegram media type is not supported for storage")
        code = "f_" + secrets.token_urlsafe(18)
        storage.save_file(
            code, stored_media.file_id, stored_type, forwarded.caption,
            owner_id=update.effective_user.id,
            file_name=getattr(media, "file_name", None),
            file_size=getattr(media, "file_size", None),
            storage_message_id=forwarded.message_id,
            storage_chat_id=CHANNEL_ID, kind="upload",
        )

        username = BOT_USERNAME
        if not username:
            me = await context.bot.get_me()
            username = me.username
        link = f"https://t.me/{username}?start={code}"
        await status.edit_text(
            "✅ <b>Tautan file berhasil dibuat</b>\n\n"
            f"🔗 <b>Tautan pribadi</b>\n<code>{link}</code>\n\n"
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
    storage.register_user(update.effective_user)
    user_record = storage.get_user(update.effective_user.id)
    if user_record and user_record["is_banned"]:
        await query.answer("Akun diblokir.", show_alert=True)
        return
    if storage.get_setting("maintenance", "OFF") == "ON" and not is_admin(update):
        await query.answer("Bot sedang maintenance.", show_alert=True)
        return
    if not await subscription_gate(update, context):
        return
    await query.answer()

    if await share_commands.proceed(update, context):
        return

    # All required channels are positively verified. Replace the gate page with
    # the requested success notice, then send the existing canonical main menu.
    success_text = (
        "🎉 <b>VERIFIKASI BERHASIL!</b>\n\n"
        "Terima kasih telah bergabung dengan seluruh channel resmi XUAN FILE SHARE.\n\n"
        "Sekarang kamu sudah bisa menggunakan seluruh layanan kami.\n\n"
        "Silakan pilih menu yang tersedia di bawah ini."
    )
    try:
        await query.edit_message_text(
            success_text,
            parse_mode=ParseMode.HTML,
        )
    except TelegramError:
        # The original gate message may already have been edited or deleted;
        # successful membership verification must still unlock the main menu.
        logger.exception(
            "Could not replace Force Subscribe page after successful verification user_id=%s",
            update.effective_user.id,
        )

    await send_start_menu(update, context)


async def kipaytest(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin-only sandbox smoke test; does not sell or deliver a product."""
    if not is_admin(update):
        return
    if os.getenv("KIPAY_MODE", "").lower() != "sandbox":
        await update.effective_message.reply_text(
            "⛔ /kipaytest hanya boleh digunakan saat KIPAY_MODE=sandbox."
        )
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /kipaytest <AMOUNT> (rupiah, angka bulat).")
        return
    amount = int(context.args[0])
    if amount < 1 or amount > 100000000:
        await update.effective_message.reply_text("Nominal harus antara Rp1 dan Rp100.000.000.")
        return

    order_ref = "SINTEST-" + secrets.token_hex(5).upper()
    try:
        client = get_gateway()
        result = await client.create_transaction(amount, order_ref)
        if str(result.get("mode", "")).lower() != "sandbox" or not str(result["trx_id"]).startswith("SBX-"):
            await update.effective_message.reply_text(
                "⛔ KiPay tidak mengembalikan transaksi sandbox. Transaksi tidak disimpan sebagai tes."
            )
            return
        payment_store.create_payment_order(order_ref, update.effective_user.id, amount, result)
        qr = await client.get_qr_png(result["trx_id"])
        caption = (
            "🧪 <b>KIPAY QRIS SANDBOX</b>\n\n"
            f"Order: <code>{order_ref}</code>\n"
            f"Transaksi: <code>{result['trx_id']}</code>\n"
            f"Nominal dasar: <b>Rp{int(result.get('requested_amount') or amount):,}</b>\n"
            f"Total QRIS: <b>Rp{int(result['amount']):,}</b>\n"
            f"Biaya gateway: Rp{int(result.get('fee_amount') or 0):,}\n"
            f"Status: <b>{result.get('status', 'pending')}</b>\n"
            f"Kedaluwarsa: {result.get('expires_at') or '-'}\n\n"
            "Ini transaksi pengujian. Tidak ada produk yang dikirim otomatis."
        )
        photo = BytesIO(qr)
        photo.name = "kipay-sandbox-qris.png"
        await update.effective_message.reply_photo(photo=photo, caption=caption, parse_mode=ParseMode.HTML)
    except (KipayError, ValueError, sqlite3.Error):
        logger.exception("KiPay sandbox test failed")
        await update.effective_message.reply_text(
            "❌ Gagal membuat QRIS sandbox. Periksa API key, mode project, dan log hosting."
        )


async def kipaystatus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    if not context.args:
        await update.effective_message.reply_text("Format: /kipaystatus <TRX_ID>")
        return
    trx_id = context.args[0]
    local = payment_store.get_payment_by_trx(trx_id)
    if not local:
        await update.effective_message.reply_text("Transaksi tidak ditemukan di database SIN.")
        return
    try:
        import sin_district
        district_order = sin_district.get_order(local["order_ref"])
        if district_order:
            await sin_district.refresh_order_payment(context.application, local["order_ref"])
            latest = payment_store.get_payment_by_trx(trx_id)
            display_status = latest["status"]
            amount = int(latest["amount"])
        else:
            response = await get_gateway().get_transaction(trx_id)
            latest_response = response.get("transaction") if isinstance(response, dict) else None
            latest_response = latest_response if isinstance(latest_response, dict) else response
            if not payment_store.matches_invoice(local, latest_response):
                await update.effective_message.reply_text("⚠️ Nominal transaksi tidak cocok. Status lokal tidak diubah.")
                return
            payment_store.update_payment_status(trx_id, latest_response)
            display_status = str(latest_response.get("status") or "unknown")
            amount = int(latest_response.get("amount") or 0)
        await update.effective_message.reply_text(
            f"Transaksi: {trx_id}\nStatus KiPay: {display_status}\n"
            f"Nominal: Rp{amount:,}\n"
            f"Status lokal: {payment_store.get_payment_by_trx(trx_id)['status']}"
        )
    except (KipayError, ValueError):

        logger.exception("KiPay status lookup failed for %s", trx_id)
        await update.effective_message.reply_text("❌ Gagal mengecek status ke KiPay.")


async def kipaysimulate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    if os.getenv("KIPAY_MODE", "").lower() != "sandbox":
        await update.effective_message.reply_text("⛔ Simulasi hanya tersedia dalam mode sandbox.")
        return
    if not context.args:
        await update.effective_message.reply_text("Format: /kipaysimulate <TRX_ID>")
        return
    trx_id = context.args[0]
    local = payment_store.get_payment_by_trx(trx_id)
    if not local:
        await update.effective_message.reply_text("Transaksi tidak ditemukan di database SIN.")
        return
    try:
        client = get_gateway()
        await client.simulate_transaction(trx_id)
        latest = await client.get_transaction(trx_id)
        if isinstance(latest, dict):
            latest = latest.get("transaction", latest)
        if not payment_store.matches_invoice(local, latest):
            await update.effective_message.reply_text("⚠️ Nominal tidak cocok. Status lokal tidak diubah.")
            return
        payment_store.update_payment_status(trx_id, latest)
        await update.effective_message.reply_text(
            f"🧪 Simulasi dikirim. Status KiPay: {latest.get('status')}. "
            "Webhook akan memperbarui status jika endpoint sudah terhubung."
        )
    except KipayError as exc:
        logger.exception("KiPay sandbox simulation failed for %s", trx_id)
        await update.effective_message.reply_text(f"❌ Simulasi gagal: {exc}")


async def _payment_post_init(application):
    await start_webhook_server(application)
    import district_alerts

    application.bot_data["restock"] = asyncio.create_task(district_alerts.worker(application.bot))
    application.bot_data["cleanup"] = asyncio.create_task(sin_runtime.cleanup_loop(application.bot))


async def _payment_post_shutdown(application):
    tasks = [application.bot_data.pop(key) for key in ("cleanup", "restock") if key in application.bot_data]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await stop_webhook_server(application)


async def createbatch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.effective_message.reply_text("⛔ Upload batch khusus admin.")
        return
    await sin_batch.begin(update, context, subscription_gate)


async def batch_upload_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        await update.callback_query.answer("Khusus admin.", show_alert=True)
        return
    await sin_batch.action(update, context, context.bot, BOT_USERNAME)


async def auto_delete(context, chat_id, message_id, delay_seconds=DELETE_AFTER):
    """Compatibility entry point for callers using the original helper."""
    sin_runtime.schedule(chat_id, message_id, delay_seconds)


def main():
    sin_runtime.configure_logging()
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN":
        raise RuntimeError("Set BOT_TOKEN in the hosting environment.")
    if CHANNEL_ID == -10012345678:
        logger.warning("CHANNEL_ID is still the example value; configure your storage channel.")

    backup = storage.backup_before_upgrade(13)
    if backup:
        logger.info("Verified pre-upgrade backup %s", backup)
    storage.init_db()
    share_store.recover()
    payment_store.init_payment_db()
    # A stopped sender cannot safely replay an ambiguous Telegram send.
    with storage.connection() as conn:
        conn.execute("""UPDATE broadcast_runs SET status='partial',finished_at=CURRENT_TIMESTAMP,
            success=(SELECT COUNT(*) FROM broadcast_recipients WHERE run_id=broadcast_runs.id AND status='sent'),
            failed=(SELECT COUNT(*) FROM broadcast_recipients WHERE run_id=broadcast_runs.id AND status='failed')
            WHERE status='sending'""")
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .job_queue(None)
        .post_init(_payment_post_init)
        .post_shutdown(_payment_post_shutdown)
        .build()
    )

    app.add_handler(TypeHandler(Update, sin_runtime.guard), group=-1)
    share_commands.register(app)
    app.add_error_handler(sin_runtime.on_error)
    app.add_handler(CommandHandler("addchannel", add_channel))
    app.add_handler(CommandHandler("delchannel", del_channel))
    app.add_handler(CommandHandler("channels", list_channels))
    app.add_handler(CommandHandler("testchannels", test_channels))
    app.add_handler(CommandHandler("setprotection", setprotection))
    app.add_handler(CommandHandler("protection", protection_status))
    app.add_handler(CommandHandler("createbatch", createbatch))
    app.add_handler(CommandHandler("genlink", genlink))
    app.add_handler(CommandHandler("kipaytest", kipaytest))
    app.add_handler(CommandHandler("kipaystatus", kipaystatus))
    app.add_handler(CommandHandler("kipaysimulate", kipaysimulate))
    app.add_handler(CallbackQueryHandler(batch_upload_callback, pattern=r"^sin_batch_(?:add|finish|cancel)$"))
    import sin_admin
    sin_admin.register(app)
    import admin_control_panel
    admin_control_panel.register(app)
    import set_txt
    set_txt.register(app)
    import sin_banners
    sin_banners.register(app)
    import sin_district
    sin_district.register(app)
    import cashback
    cashback.register(app)
    import sin_product_admin
    sin_product_admin.register(app)
    import admin_help_center
    admin_help_center.register(app)
    import sin_hub
    sin_hub.register(app)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(
        check_subscription_callback, pattern="^sin_check_subscription$"
    ))
    app.add_handler(MessageHandler(
        filters.ChatType.PRIVATE & (filters.PHOTO | filters.VIDEO | filters.AUDIO | filters.Document.ALL
        | filters.ANIMATION | filters.VOICE | filters.VIDEO_NOTE | filters.Sticker.ALL),
        handle_upload,
    ))

    app.add_handler(CallbackQueryHandler(sin_hub.unknown))
    logger.info("SIN - FILE SHARE started; persistent link storage enabled.")
    app.run_polling()


if __name__ == "__main__":
    main()
