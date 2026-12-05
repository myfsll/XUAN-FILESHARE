import asyncio
import logging
import os
import secrets
import sqlite3
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
import sin_batch
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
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


def welcome_keyboard() -> InlineKeyboardMarkup:
    """Build the three-button welcome menu from the dedicated welcome module."""
    from sin_welcome import welcome_keyboard as build_welcome_keyboard
    return build_welcome_keyboard()


def build_admin_help_text() -> str:
    """Only commands installed by sin_admin plus core handlers."""
    return (
        "<b>SIN - FILE SHARE | ADMIN HELP</b>\n\n"
        "<b>1. User Management</b>\n"
        "/users [PAGE] — Daftar pengguna.\n/userinfo &lt;USER_ID&gt; — Detail pengguna.\n"
        "/ban &lt;USER_ID&gt; — Blokir pengguna.\n/unban &lt;USER_ID&gt; — Buka blokir.\n"
        "/banned — Daftar pengguna diblokir.\n/userstats — Statistik pengguna.\n\n"
        "<b>2. File Management</b>\n"
        "/files [PAGE] — Daftar file.\n/fileinfo &lt;FILE_ID&gt; — Detail file.\n"
        "/setprotection &lt;ON/OFF&gt; — Aktifkan/nonaktifkan perlindungan konten.\n"
        "/protection — Lihat status perlindungan konten.\n"
        "/searchfile &lt;QUERY&gt; — Cari file.\n/deletefile &lt;FILE_ID&gt; — Hapus indeks file dengan konfirmasi.\n"
        "/storage — Informasi storage.\n/cleanup — Pembersihan aman.\n"
        "/createbatch — Mulai upload multi-file.\n/batches [PAGE] — Daftar batch.\n"
        "/batchinfo &lt;BATCH_ID&gt; — Detail batch.\n/deletebatch &lt;BATCH_ID&gt; — Nonaktifkan batch.\n"
        "/searchbatch &lt;QUERY&gt; — Cari batch.\n/batch_stats — Statistik batch.\n"
        "/setbatchlimit &lt;NUMBER&gt; — Atur batas file batch.\n\n"
        "<b>3. Force Subscribe Management</b>\n"
        "/addchannel &lt;CHAT_ID&gt; — Tambah channel wajib.\n/delchannel &lt;CHAT_ID&gt; — Hapus channel wajib.\n"
        "/channels — Daftar channel wajib.\n/testchannels — Uji akses bot.\n\n"
        "<b>4. Broadcast Management</b>\n"
        "/broadcast &lt;TEXT&gt; — Siapkan broadcast teks dengan konfirmasi.\n"
        "/broadcaststats — Statistik broadcast terakhir.\n/cancelbroadcast — Batalkan broadcast berjalan.\n\n"
        "<b>5. Bot Configuration</b>\n"
        "/setwelcome &lt;TEXT&gt; — Atur welcome message.\n/getwelcome — Lihat welcome aktif.\n"
        "/setlogchannel &lt;CHAT_ID&gt; — Simpan ID channel log.\n/setmaintenance &lt;ON/OFF&gt; — Mode maintenance.\n"
        "/botinfo — Informasi bot.\n\n"
        "<b>6. Statistics &amp; Monitoring</b>\n"
        "/stats — Statistik keseluruhan.\n/uptime — Durasi bot aktif.\n/ping — Respons bot.\n"
        "/system — CPU/RAM jika psutil tersedia.\n/activity — Ringkasan aktivitas.\n/logs — Info log hosting.\n\n"
        "<b>7. Maintenance &amp; Database</b>\n"
        "/backup — Buat dan kirim backup SQLite.\n/dbstats — Statistik database.\n"
        "/dbcheck — Integrity check.\n/health — Pemeriksaan kesehatan.\n\n"
        "<b>8. Payment Gateway</b>\n"
        "/kipaytest &lt;AMOUNT&gt; — Buat QRIS sandbox untuk pengujian admin.\n"
        "/kipaystatus &lt;TRX_ID&gt; — Periksa status dan rekonsiliasi transaksi.\n"
        "/kipaysimulate &lt;TRX_ID&gt; — Simulasikan pembayaran sandbox.\n\n"
        "<b>9. SIN DISTRICT Store</b>\n"
        "/district_products — Daftar produk.\n/district_addproduct HARGA | CHAT_ID | NAMA | DESKRIPSI — Tambah produk.\n"
        "/district_stock &lt;ID&gt; &lt;STOK|-1&gt; — Atur stok.\n/district_orders — Daftar order.\n"
        "/district_order &lt;ORDER_REF&gt; — Detail dan progres order.\n"
        "/district_voucher CODE percent|fixed VALUE [MIN] — Buat voucher.\n"
        "/district_retry &lt;ORDER_REF&gt; — Ulangi pengiriman.\n"
        "/district_testimonial &lt;ORDER_REF&gt; — Buat format testimoni lama.\n"
        "/settestichannel &lt;CHANNEL_ID&gt; — Atur channel publikasi testimoni.\n"
        "/testichannel — Cek channel dan izin publikasi.\n"
        "/testimoni — Kirim contoh testimoni ke channel.\n"
        "/deltestichannel — Hapus channel dengan konfirmasi.\n"
        "/retrytestimoni &lt;ORDER_ID&gt; — Ulangi publikasi testimoni PAID.\n"
        "/reports — Daftar laporan bug/CS terbaru.\n"
        "/setbanner welcome|district|listvip|bulkvip — Atur banner menu.\n"
        "/bannerlist — Lihat banner yang tersimpan.\n/deletebanner <TYPE> — Hapus banner menu.\n"
        "/setproductbanner <PRODUCT_ID> — Atur foto sampel produk.\n"
        "/deleteproductbanner <PRODUCT_ID> — Hapus foto sampel produk.\n"
        "/productbanners — Daftar foto sampel produk."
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
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    storage.register_user(update.effective_user)
    user_record = storage.get_user(update.effective_user.id)
    if user_record and user_record["is_banned"]:
        await update.effective_message.reply_text("⛔ Akun kamu diblokir dari penggunaan bot.")
        return
    if storage.get_setting("maintenance", "OFF") == "ON" and not is_admin(update):
        await update.effective_message.reply_text("🛠 Bot sedang maintenance. Silakan coba lagi nanti.")
        return
    if context.args:
        if context.args[0].startswith("b_"):
            context.user_data["pending_batch_token"] = context.args[0]
        else:
            context.user_data["pending_file_code"] = context.args[0]
    if not await subscription_gate(update, context):
        return

    if context.args:
        code = context.args[0]
        if code.startswith("b_"):
            context.user_data.pop("pending_batch_token", None)
            batch = storage.get_batch_by_token(code)
            if not batch:
                await update.message.reply_text("❌ Batch link tidak valid atau sudah nonaktif.")
                return
            delivered = failed = 0
            failed_names = []
            storage.record_batch_access(batch["batch_id"])
            for item in batch["files"]:
                try:
                    sent = await sin_batch.deliver_file(context.bot, update.effective_chat.id, item)
                    storage.record_delivery(update.effective_user.id, file_code=item["code"], batch_id=batch["batch_id"], success=True)
                    asyncio.create_task(auto_delete(context, update.effective_chat.id, sent.message_id))
                    delivered += 1
                except Exception:
                    storage.record_delivery(update.effective_user.id, file_code=item["code"], batch_id=batch["batch_id"], success=False)
                    failed += 1
                    failed_names.append(item.get("file_name") or item["code"])
                    logger.exception("Batch item failed: %s", item["code"])
            failure_note = "\nGagal: " + ", ".join(failed_names[:10]) if failed_names else ""
            await update.message.reply_text(f"✅ Batch selesai. Berhasil: {delivered}; gagal: {failed}." + failure_note)
            return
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
                    chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
                )
            elif data["file_type"] == "video":
                sent = await context.bot.send_video(
                    chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
                )
            elif data["file_type"] == "audio":
                sent = await context.bot.send_audio(
                    chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
                )
            else:
                sent = await context.bot.send_document(
                    chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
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

    # Plain /start always opens the welcome landing page. FileShare deep
    # links continue to be handled by the original delivery path above.
    from sin_welcome import show_welcome
    await show_welcome(update, context)


# ================= FILE UPLOAD =================
async def handle_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    storage.register_user(update.effective_user)
    user_record = storage.get_user(update.effective_user.id)
    if user_record and user_record["is_banned"]:
        await update.effective_message.reply_text("⛔ Akun kamu diblokir dari penggunaan bot.")
        return
    if storage.get_setting("maintenance", "OFF") == "ON" and not is_admin(update):
        await update.effective_message.reply_text("🛠 Bot sedang maintenance.")
        return
    if context.user_data.get("sin_pending_banner"):
        import sin_banners
        if await sin_banners.receive_banner_photo(update, context):
            return

    if not await subscription_gate(update, context):
        return

    msg = update.effective_message
    if not (msg.photo or msg.video or msg.document or msg.audio):
        return

    if context.user_data.get("sin_batch_upload") is not None:
        await sin_batch.capture(update, context, context.bot, subscription_gate, CHANNEL_ID)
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
        media = msg.document or msg.video or msg.audio or (msg.photo[-1] if msg.photo else None)
        storage.save_file(
            code, file_id, file_type, forwarded.caption,
            owner_id=update.effective_user.id,
            file_name=getattr(media, "file_name", None),
            file_size=getattr(media, "file_size", None),
            storage_message_id=forwarded.message_id,
            storage_chat_id=CHANNEL_ID,
        )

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

    batch_token = context.user_data.pop("pending_batch_token", None)
    if batch_token:
        batch = storage.get_batch_by_token(batch_token)
        if not batch:
            await query.edit_message_text("❌ Batch tidak ditemukan atau sudah nonaktif.")
            return
        ok = failed = 0
        failed_names = []
        storage.record_batch_access(batch["batch_id"])
        for item in batch["files"]:
            try:
                sent = await sin_batch.deliver_file(context.bot, query.message.chat_id, item)
                storage.record_delivery(update.effective_user.id, file_code=item["code"], batch_id=batch["batch_id"], success=True)
                asyncio.create_task(auto_delete(context, query.message.chat_id, sent.message_id))
                ok += 1
            except Exception:
                storage.record_delivery(update.effective_user.id, file_code=item["code"], batch_id=batch["batch_id"], success=False)
                failed += 1
                failed_names.append(item.get("file_name") or item["code"])
                logger.exception("Batch delivery after subscription failed")
        failure_note = "\nGagal: " + ", ".join(failed_names[:10]) if failed_names else ""
        await query.edit_message_text(f"✅ Batch selesai. Berhasil: {ok}; gagal: {failed}." + failure_note)
        return

    code = context.user_data.pop("pending_file_code", None)
    if code:
        data = storage.get_file(code)
        if not data:
            await query.edit_message_text("❌ Link file tidak ditemukan atau sudah tidak tersedia.")
            return
        try:
            if data["file_type"] == "photo":
                sent = await context.bot.send_photo(
                    query.message.chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
                )
            elif data["file_type"] == "video":
                sent = await context.bot.send_video(
                    query.message.chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
                )
            elif data["file_type"] == "audio":
                sent = await context.bot.send_audio(
                    query.message.chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
                )
            else:
                sent = await context.bot.send_document(
                    query.message.chat_id, data["file_id"], caption=data["caption"],
                    protect_content=storage.get_setting("protect_content", "OFF") == "ON",
                )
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
            refreshed = await sin_district.refresh_order_payment(context.application, local["order_ref"])
            latest = payment_store.get_payment_by_trx(trx_id)
            display_status = latest["status"]
            amount = int(latest["amount"])
        else:
            response = await get_gateway().get_transaction(trx_id)
            latest_response = response.get("transaction") if isinstance(response, dict) else None
            latest_response = latest_response if isinstance(latest_response, dict) else response
            if int(latest_response.get("amount") or 0) != int(local["amount"]):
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
        if int(latest.get("amount") or 0) != int(local["amount"]):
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


async def _payment_post_shutdown(application):
    await stop_webhook_server(application)


async def createbatch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await sin_batch.begin(update, context, subscription_gate)


async def batch_upload_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await sin_batch.action(update, context, context.bot, BOT_USERNAME)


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
    payment_store.init_payment_db()
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .job_queue(None)
        .post_init(_payment_post_init)
        .post_shutdown(_payment_post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("addchannel", add_channel))
    app.add_handler(CommandHandler("delchannel", del_channel))
    app.add_handler(CommandHandler("channels", list_channels))
    app.add_handler(CommandHandler("testchannels", test_channels))
    app.add_handler(CommandHandler("help", admin_help))
    app.add_handler(CommandHandler("setprotection", setprotection))
    app.add_handler(CommandHandler("protection", protection_status))
    app.add_handler(CommandHandler("createbatch", createbatch))
    app.add_handler(CommandHandler("kipaytest", kipaytest))
    app.add_handler(CommandHandler("kipaystatus", kipaystatus))
    app.add_handler(CommandHandler("kipaysimulate", kipaysimulate))
    app.add_handler(CallbackQueryHandler(batch_upload_callback, pattern=r"^sin_batch_(?:add|finish|cancel)$"))
    import sin_admin
    sin_admin.register(app)
    import sin_banners
    sin_banners.register(app)
    import sin_district
    sin_district.register(app)
    import sin_welcome
    sin_welcome.register(app)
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
