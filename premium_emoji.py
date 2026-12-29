"""Central TG Mac Icons mapping for Telegram button custom emoji.

Premium button icons are opt-in. Set SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS=1 only
after confirming the bot meets Telegram's eligibility requirements:
- an additional username purchased on Fragment; OR
- messages are sent directly to private/group/supergroup chats and the bot
  owner's Telegram account has Premium.

When disabled (default), button text/callbacks/URLs remain untouched.
"""
import os
import re
from telegram import InlineKeyboardButton as TelegramInlineKeyboardButton

ENABLE_PREMIUM_BUTTON_ICONS = os.getenv(
    "SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS", "0"
).strip().lower() in {"1", "true", "yes", "on"}

# Verified TG iOS & macOS Icons (t.me/addemoji/tgmacicons) custom_emoji_id values.
PREMIUM_EMOJI = {
    "home": "5257963315258204021",
    "back": "5258236805890710909",
    "next": "5258073068852485953",
    "close": "5260342697075416641",
    "settings": "5258096772776991776",
    "product": "5258260149037965799",
    "folder": "5257969839313526622",
    "vip": "5258185631355378853",
    "cart": "5258260149037965799",
    "wallet": "5258204546391351475",
    "payment": "5258204546391351475",
    "history": "5258419835922030550",
    "timer": "5258258882022612173",
    "success": "5260726538302660868",
    "confirm": "5260416304224936047",
    "cancel": "5260342697075416641",
    "delete": "5258130763148172425",
    "add": "5258108352008823107",
    "edit": "5258331647358540449",
    "user": "5258011929993026890",
    "admin": "5258362837411045098",
    "stats": "5258391025281408576",
    "notification": "5260264520080695245",
    "help": "5258328383183396223",
    "link": "5260730055880876557",
    "file": "5257965810634202885",
    "upload": "5260652420052032852",
    "download": "5258336354642697821",
    "refresh": "5258420634785947640",
    "search": "5429571366384842791",
    "info": "5258503720928288433",
    "security": "5258476306152038031",
    "lock": "5258476306152038031",
    "briefcase": "5258260149037965799",
    "profile": "5260399854500191689",
    "chat": "5258215846450305872",
    "image": "5257974976094412956",
    "phone": "5258337316715373336",
    "share": "5260450573768990626",
    "premium": "5280962371207077415",
}

# Match button purpose using its existing label and callback_data. The mapping
# never changes the visible label or callback payload.
_KEYWORDS = (
    (("home", "main menu", "menu utama", "beranda"), "home"),
    (("back", "kembali", "sebelumnya", "return"), "back"),
    (("close", "tutup", "cancel", "batal", "no, ", "tidak"), "cancel"),
    (("setting", "pengaturan", "config"), "settings"),
    (("vip", "favorite", "favorit", "list vip"), "vip"),
    (("cart", "keranjang", "belanja", "order", "beli"), "cart"),
    (("wallet", "payment", "pembayaran", "bayar", "kipay"), "payment"),
    (("qris", "qr code", "scan"), "payment"),
    (("history", "riwayat", "transaksi", "transaction"), "history"),
    (("success", "berhasil", "done", "selesai"), "success"),
    (("confirm", "konfirmasi", "verifikasi", "approve", "ya, "), "confirm"),
    (("delete", "hapus", "remove", "nonaktifkan"), "delete"),
    (("add", "tambah", "create", "buat", "new product"), "add"),
    (("edit", "ubah", "change", "update"), "edit"),
    (("admin", "administrator"), "admin"),
    (("user", "pengguna", "member", "pelanggan"), "user"),
    (("statistic", "statistik", "analytics", "chart"), "stats"),
    (("notification", "notifikasi", "bell"), "notification"),
    (("help", "bantuan", "panduan", "guide"), "help"),
    (("link", "url", "tautan"), "link"),
    (("file", "dokumen", "document"), "file"),
    (("upload", "unggah", "kirim file"), "upload"),
    (("download", "unduh"), "download"),
    (("refresh", "reload", "muat ulang"), "refresh"),
    (("search", "cari", "pencarian"), "search"),
    (("info", "informasi", "detail"), "info"),
    (("security", "keamanan", "lock", "proteksi"), "security"),
    (("expire", "expired", "kedaluwarsa", "timer", "durasi"), "timer"),
    (("profile", "profil", "akun"), "profile"),
    (("folder", "kategori", "product", "produk", "store", "toko"), "product"),
    (("briefcase", "batch", "borong"), "briefcase"),
    (("share", "bagikan", "forward"), "share"),
    (("contact", "hubungi", "telepon", "call"), "phone"),
    (("photo", "image", "gambar", "banner"), "image"),
    (("chat", "support", "diskusi"), "chat"),
    (("premium", "upgrade"), "premium"),
)


def icon_for_button(text, callback_data=None):
    if not ENABLE_PREMIUM_BUTTON_ICONS:
        return None
    haystack = f"{text or ''} {callback_data or ''}".lower()
    for keywords, key in _KEYWORDS:
        if any(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", haystack) for word in keywords):
            return PREMIUM_EMOJI.get(key)
    return None


class PremiumInlineKeyboardButton(TelegramInlineKeyboardButton):
    """Drop-in PTB button that optionally adds a mapped custom icon."""

    def __init__(self, *args, **kwargs):
        label = kwargs.get("text", args[0] if args else "")
        callback_data = kwargs.get("callback_data")
        icon_id = kwargs.get("icon_custom_emoji_id") or icon_for_button(
            label, callback_data
        )
        if icon_id:
            kwargs["icon_custom_emoji_id"] = icon_id
        super().__init__(*args, **kwargs)
