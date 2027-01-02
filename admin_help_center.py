"""Admin-only categorized Help Center for SIN DISTRICT / XUAN-FILESHARE."""
import html
from district_admin import GUIDE

from telegram import InlineKeyboardMarkup
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler

PREFIX = "admin_help:"

# Only commands found in the live CommandHandler registry are displayed.
CATEGORIES = {
    "store": ("HELP STORE", {cmd: (f"/{cmd} {syntax}",description) for cmd,(syntax,description) in GUIDE.items()}),
    "product": ("HELP PRODUCT", {
        "district_addproduct": ("/district_addproduct <HARGA> | <CHAT_ID> | <NAMA> | <DESKRIPSI>", "Menambahkan produk dan memverifikasi akses bot ke tujuan."),
        "addproduct": ("/addproduct <HARGA> | <CHAT_ID> | <NAMA> | <DESKRIPSI>", "Alias singkat untuk menambahkan produk; command lama tetap didukung."),
        "district_products": ("/district_products [HALAMAN]", "Menampilkan produk, harga, stok, dan status aktif."),
        "district_stock": ("/district_stock <PRODUCT_ID> <STOK|-1>", "Mengubah stok; -1 berarti unlimited."),
        "deleteproduct": ("/deleteproduct <PRODUCT_ID>", "Mengarsipkan produk setelah konfirmasi; order lama dipertahankan."),
        "changeproduct": ("/changeproduct <PRODUCT_ID>", "Mengubah nama, harga, deskripsi, banner, atau status produk."),
        "productid": ("/productid [PRODUCT_ID]", "Melihat daftar ID produk atau detail satu produk."),
        "products": ("/products", "Alias daftar produk admin."),

    }),
    "banner": ("HELP BANNER", {
        "setbanner": ("/setbanner <welcome|profile|fileshare|history|support|district|listvip|bulkvip|cart|checkout|preview|categories|filter|search|restock|payment>", "Meminta foto baru untuk banner menu."),
        "bannerlist": ("/bannerlist [HALAMAN]", "Menampilkan banner menu dan foto produk yang tersimpan."),
        "deletebanner": ("/deletebanner <welcome|profile|fileshare|history|support|district|listvip|bulkvip|cart|checkout|preview|categories|filter|search|restock|payment>", "Menghapus banner menu."),
        "setproductbanner": ("/setproductbanner <PRODUCT_ID>", "Mengatur foto sampel berdasarkan ID produk."),
        "deleteproductbanner": ("/deleteproductbanner <PRODUCT_ID>", "Menghapus foto sampel produk."),
        "productbanners": ("/productbanners [HALAMAN]", "Menampilkan daftar foto sampel produk."),
    }),
    "order": ("HELP ORDER", {
        "reports": ("/reports", "Membaca laporan pelanggan terbaru dan status notifikasi admin."),
        "district_orders": ("/district_orders", "Menampilkan pesanan terbaru."),
        "district_order": ("/district_order <ORDER_REF>", "Melihat detail dan progres pesanan."),
        "district_retry": ("/district_retry <ORDER_REF>", "Mencoba ulang pengiriman akses yang gagal."),
        "district_testimonial": ("/district_testimonial <ORDER_REF>", "Membuat format testimoni dari pesanan."),
    }),
    "payment": ("HELP PAYMENT", {
        "kipaytest": ("/kipaytest <AMOUNT>", "Membuat QRIS sandbox untuk tes admin; tidak mengirim produk."),
        "kipaystatus": ("/kipaystatus <TRX_ID>", "Memeriksa status transaksi dan menyinkronkan status lokal."),
        "kipaysimulate": ("/kipaysimulate <TRX_ID>", "Simulasi pembayaran saat KIPAY_MODE=sandbox."),
    }),
    "channel": ("HELP CHANNEL", {
        "addchannel": ("/addchannel <CHAT_ID>", "Menambahkan channel wajib Force Subscribe."),
        "delchannel": ("/delchannel <CHAT_ID>", "Menghapus channel wajib."),
        "channels": ("/channels", "Melihat daftar channel wajib."),
        "testchannels": ("/testchannels", "Memeriksa akses bot dan status admin channel."),
    }),
    "testimoni": ("HELP TESTIMONI", {
        "settestichannel": ("/settestichannel <CHANNEL_ID>", "Mengatur channel publikasi testimoni."),
        "testichannel": ("/testichannel", "Memeriksa konfigurasi dan izin publikasi."),
        "testimoni": ("/testimoni", "Mengirim contoh testimoni ke channel."),
        "deltestichannel": ("/deltestichannel", "Menghapus konfigurasi channel setelah konfirmasi."),
        "retrytestimoni": ("/retrytestimoni <ORDER_ID>", "Retry publikasi testimoni untuk pembayaran PAID terverifikasi."),
    }),
    "system": ("HELP SYSTEM", {
        "botinfo": ("/botinfo", "Menampilkan informasi bot dan runtime yang aman."),
        "stats": ("/stats", "Menampilkan statistik penggunaan."),
        "uptime": ("/uptime", "Menampilkan durasi proses bot aktif."),
        "ping": ("/ping", "Memeriksa respons bot."),
        "system": ("/system", "Menampilkan CPU/RAM jika psutil tersedia."),
        "activity": ("/activity", "Menampilkan ringkasan aktivitas."),
        "logs": ("/logs", "Menampilkan informasi log hosting."),
        "setmaintenance": ("/setmaintenance <ON|OFF>", "Mengatur mode maintenance."),
        "setlogchannel": ("/setlogchannel <CHAT_ID>", "Menyimpan ID channel log; forwarding otomatis belum aktif."),
    }),
    "database": ("HELP DATABASE", {
        "backup": ("/backup", "Membuat dan mengirim backup SQLite."),
        "dbstats": ("/dbstats", "Menampilkan statistik database."),
        "dbcheck": ("/dbcheck", "Menjalankan SQLite integrity_check."),
        "health": ("/health", "Memeriksa kesehatan proses dan integritas database."),
    }),
    "security": ("HELP SECURITY", {
        "users": ("/users [PAGE]", "Menampilkan daftar pengguna."),
        "userinfo": ("/userinfo <USER_ID>", "Melihat informasi pengguna."),
        "ban": ("/ban <USER_ID>", "Memblokir pengguna."),
        "unban": ("/unban <USER_ID>", "Membuka blokir pengguna."),
        "banned": ("/banned [PAGE]", "Menampilkan daftar pengguna diblokir."),
        "userstats": ("/userstats", "Menampilkan statistik pengguna."),
        "setprotection": ("/setprotection <ON|OFF>", "Mengatur proteksi konten untuk pengiriman berikutnya."),
        "protection": ("/protection", "Melihat status proteksi konten."),
    }),
    "cashback": ("👛 XUAN CASHBACK WALLET", {
        "cashbacksettings": ("/cashbacksettings", "Melihat seluruh pengaturan cashback."),
        "cashbackon": ("/cashbackon", "Mengaktifkan program cashback."),
        "cashbackoff": ("/cashbackoff", "Menonaktifkan program cashback."),
        "setcashback": ("/setcashback <PERSEN> | /setcashback fixed <NOMINAL>", "Mengatur persentase cashback."),
        "addcashback": ("/addcashback <USER_ID> <NOMINAL> [ALASAN]", "Menambahkan saldo cashback manual beserta audit."),
        "deductcashback": ("/deductcashback <USER_ID> <NOMINAL> [ALASAN]", "Mengurangi saldo cashback manual beserta audit."),
        "cashbackuser": ("/cashbackuser <USER_ID>", "Melihat saldo cashback pengguna."),
        "cashbackstats": ("/cashbackstats", "Melihat statistik cashback."),
        "cashbackhistory": ("/cashbackhistory", "Melihat riwayat cashback."),
    }),
    "settxt": ("📝 SET TXT MANAGEMENT", {
        "setwelcometxt": ("/setwelcometxt", "Mengatur pesan welcome/start."),
        "setlistviptxt": ("/setlistviptxt", "Mengatur teks katalog LIST VIP."),
        "sethelptxt": ("/sethelptxt", "Mengatur teks HELP."),
        "setabouttxt": ("/setabouttxt", "Mengatur teks ABOUT."),
        "setordertxt": ("/setordertxt", "Mengatur teks informasi order."),
        "setpaymenttxt": ("/setpaymenttxt", "Mengatur teks instruksi pembayaran."),
        "setpaidtxt": ("/setpaidtxt", "Mengatur teks pembayaran berhasil."),
        "setpendingtxt": ("/setpendingtxt", "Mengatur teks pembayaran pending."),
        "setfailedtxt": ("/setfailedtxt", "Mengatur teks pembayaran gagal."),
        "settestitxt": ("/settestitxt", "Mengatur teks testimonial."),
        "setbroadcasttxt": ("/setbroadcasttxt", "Mengatur template broadcast."),
        "settxt": ("/settxt", "Melihat daftar konfigurasi teks."),
    }),
    "developer": ("HELP DEVELOPER", {
        "files": ("/files [PAGE]", "Menampilkan indeks file."),
        "fileinfo": ("/fileinfo <FILE_ID>", "Melihat metadata file."),
        "searchfile": ("/searchfile <QUERY>", "Mencari file."),
        "deletefile": ("/deletefile <FILE_ID>", "Menonaktifkan tautan dengan konfirmasi."),
        "linkinfo": ("/linkinfo <kode>", "Detail kebijakan dan akses."),
        "setexpire": ("/setexpire <kode> <durasi>", "Contoh 1h, 7d atau permanent."),
        "setlimit": ("/setlimit <kode> <jumlah>", "Batas akses atau unlimited."),
        "setpassword": ("/setpassword <kode>", "Atur password secara privat."),
        "removepassword": ("/removepassword <kode>", "Hapus password."),
        "revoke": ("/revoke <kode>", "Nonaktifkan akses."),
        "restore": ("/restore <kode>", "Pulihkan tautan."),
        "resume": ("/resume [sesi]", "Lanjutkan file yang aman."),
        "filestats": ("/filestats", "Statistik akses dan pengiriman."),
        "storageinfo": ("/storageinfo", "Estimasi ukuran dan jadwal hapus."),
        "topfiles": ("/topfiles [halaman]", "File terpopuler."),
        "ownerfiles": ("/ownerfiles <ID> [halaman]", "Cari berdasarkan pemilik."),
        "deliveries": ("/deliveries [halaman]", "Tinjau kegagalan dan sesi tertunda."),
        "storage": ("/storage", "Menampilkan ringkasan metadata storage."),
        "cleanup": ("/cleanup", "Membersihkan session batch kedaluwarsa."),
        "createbatch": ("/createbatch", "Memulai sesi upload multi-file dengan sistem batch SIN HUB."),
        "genlink": ("/genlink (reply ke pesan storage)", "Mengambil tautan dari pesan channel storage."),
        "batches": ("/batches [PAGE]", "Menampilkan daftar batch."),
        "batchinfo": ("/batchinfo <BATCH_ID>", "Melihat detail batch."),
        "deletebatch": ("/deletebatch <BATCH_ID>", "Menonaktifkan batch dengan konfirmasi."),
        "searchbatch": ("/searchbatch <QUERY>", "Mencari batch."),
        "batch_stats": ("/batch_stats", "Menampilkan statistik batch."),
        "setbatchlimit": ("/setbatchlimit <NUMBER>", "Mengatur batas file per batch."),
        "broadcast": ("/broadcast <TEXT>", "Menyiapkan broadcast teks dengan konfirmasi."),
        "broadcaststats": ("/broadcaststats", "Menampilkan hasil broadcast terakhir."),
        "cancelbroadcast": ("/cancelbroadcast", "Membatalkan broadcast berjalan."),
    }),
}


def _admin(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)


def _registered_commands(application):
    registered = set()
    for handlers in application.handlers.values():
        for handler in handlers:
            commands = getattr(handler, "commands", None)
            if commands:
                registered.update(str(command).lower() for command in commands)
    return registered


def _available_categories(application):
    registered = _registered_commands(application)
    available = {}
    for key, (title, commands) in CATEGORIES.items():
        entries = [(name, spec) for name, spec in commands.items() if name in registered]
        if entries:
            available[key] = (title, entries)
    return available


def _button(label, action):
    return InlineKeyboardButton(label, callback_data=PREFIX + action)


def _home_keyboard(application):
    from keyboard_layout import build_two_column_keyboard, build_single_column_keyboard
    buttons = [_button(title, "category:" + key)
               for key, (title, _) in _available_categories(application).items()]
    rows = list(build_two_column_keyboard(buttons).inline_keyboard)
    rows.extend(build_single_column_keyboard([
        _button("KEMBALI KE MENU UTAMA", "main")
    ]).inline_keyboard)
    return InlineKeyboardMarkup(rows)


def _category_keyboard():
    from keyboard_layout import build_single_column_keyboard
    return build_single_column_keyboard([
        _button("KEMBALI KE HELP CENTER", "home"),
        _button("KEMBALI KE MENU UTAMA", "main"),
    ])


async def _replace_with_text(query, text, markup):
    """Replace a media message when its caption cannot safely hold the help page."""
    message = query.message
    sent = await message.reply_text(
        text, reply_markup=markup, parse_mode=ParseMode.HTML
    )
    try:
        await message.delete()
    except TelegramError:
        # The replacement is already visible; failure to remove the old menu
        # must not make navigation fail.
        import logging
        logging.getLogger(__name__).warning(
            "Could not remove previous Help Center media message", exc_info=True
        )
    return sent


async def _edit_or_send(query, text, markup):
    message = query.message
    kwargs = {"reply_markup": markup, "parse_mode": ParseMode.HTML}
    if message.text is not None:
        try:
            return await message.edit_text(text, **kwargs)
        except TelegramError:
            return await _replace_with_text(query, text, markup)

    is_media = bool(
        message.caption is not None or message.photo
        or message.video or message.document
    )
    if is_media:
        # Telegram captions have a 1024 UTF-16-code-unit limit. Longer help
        # categories (notably DEVELOPER) must become a normal text message.
        caption_units = len(text.encode("utf-16-le")) // 2
        if caption_units <= 1000:
            try:
                return await message.edit_caption(
                    caption=text, reply_markup=markup, parse_mode=ParseMode.HTML
                )
            except TelegramError:
                pass
        return await _replace_with_text(query, text, markup)

    return await message.reply_text(text, **kwargs)


async def admin_help(update, context):
    if not _admin(update):
        await update.effective_message.reply_text(
            "⛔ Command /help dan Help Center hanya tersedia untuk admin.\n\n"
            "👛 <b>XUAN CASHBACK WALLET</b>\n"
            "/mycashback — Melihat saldo cashback.\n"
            "/cashback — Informasi program cashback.\n"
            "/cashbackhistory — Melihat riwayat cashback.",
            parse_mode=ParseMode.HTML)
        return
    # Never expose the admin command catalogue in a group or supergroup.
    # Otherwise a permitted admin could inadvertently reveal it to ordinary members.
    effective_chat = getattr(update, "effective_chat", None)
    chat_type = getattr(effective_chat, "type", None)
    if chat_type is None:
        chat_type = getattr(getattr(update.effective_message, "chat", None), "type", None)
    if chat_type != "private":
        await update.effective_message.reply_text(
            "Demi keamanan, Help Center admin hanya dapat dibuka melalui chat pribadi bot."
        )
        return
    if not _available_categories(context.application):
        await update.effective_message.reply_text("Help Center belum memiliki command admin yang terdaftar.")
        return
    text = "<b>🛠️ SIN DISTRICT — ADMIN HELP CENTER</b>\n\nPilih kategori untuk melihat daftar perintah dan panduan penggunaannya."
    await update.effective_message.reply_text(
        text, reply_markup=_home_keyboard(context.application), parse_mode=ParseMode.HTML
    )


async def help_callback(update, context):
    query = update.callback_query
    if not query or not query.data or not query.data.startswith(PREFIX):
        return
    if not _admin(update):
        await query.answer("Akses ditolak. Help Center hanya untuk admin.", show_alert=True)
        return
    if not query.message:
        await query.answer("Pesan Help Center tidak tersedia.", show_alert=True)
        return
    if query.message.chat_id != query.from_user.id:
        await query.answer("Help Center hanya dapat digunakan di chat pribadi admin.", show_alert=True)
        return

    payload = query.data[len(PREFIX):]
    categories = _available_categories(context.application)
    await query.answer()
    if payload == "home":
        text = "<b>🛠️ SIN HUB — CENTRAL ADMIN PANEL</b>\n\nPilih kategori untuk melihat daftar perintah dan panduan penggunaannya."
        await _edit_or_send(query, text, _home_keyboard(context.application))
    elif payload == "main":
        import sin_district
        await sin_district.show_shop_menu(update, context, edit=True)
    elif payload.startswith("category:"):
        key = payload.split(":", 1)[1]
        category = categories.get(key)
        if not category:
            await _edit_or_send(query, "Kategori tidak tersedia atau tidak memiliki command aktif.", _home_keyboard(context.application))
            return
        title, commands = category
        lines = [f"<b>{html.escape(title)}</b>", ""]
        for _, (usage, description) in commands:
            lines.extend([f"<code>{html.escape(usage)}</code> — {html.escape(description)}", ""])
        await _edit_or_send(query, "\n".join(lines).rstrip(), _category_keyboard())
    else:
        await _edit_or_send(query, "Tombol Help Center tidak valid atau sudah kedaluwarsa.", _home_keyboard(context.application))


def register(application):
    application.add_handler(CommandHandler(["adminhelp", "adminpanel", "help"], admin_help))
    application.add_handler(CallbackQueryHandler(help_callback, pattern=r"^admin_help:"))
