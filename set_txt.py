"""Persistent Telegram text-template management for XUAN FILE SHARE."""
import html
from sin_ui import greeting
import logging
import re
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from html.parser import HTMLParser
from telegram import InlineKeyboardMarkup
from keyboard_layout import build_keyboard
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, MessageHandler, CallbackQueryHandler, filters
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from rich_text_engine import message_to_html, entities_json, serialize_entities, rich_message_to_html, get_rich_message_payload
import sin_fileshare_db as db

log = logging.getLogger("sin-set-txt")
SESSION_KEY = "set_txt_pending"
PREFIX = "settxt:"
MAX_TEXT = 4096

DEFAULTS = {
    "sample":"<b>Sample produk</b>",
    "restock":"<b>🔔 STOK TERSEDIA KEMBALI</b>",
    "bulkvip":"<b>🛒 BORONG VIP</b>",
    "preview":"<b>DETAIL PRODUK</b>",
    "cart":"<b>🛒 KERANJANG</b>",
    "checkout":"<b>RINGKASAN PESANAN</b>",
    "categories":"<b>KATEGORI</b>",
    "filter":"<b>FILTER DAN URUTAN</b>",
    "search":"<b>PENCARIAN</b>",
    "welcome": ("<b>S I N - H U B</b>\n\nHalo, {first_name}! ✨\n"
                "{greeting} dan selamat datang di SIN-HUB.\n\n{ACCOUNT}\n\nSilakan pilih layanan di bawah ini."),
    "listvip": "🛍️ <b>LIST VIP</b>\nPilih produk yang ingin kamu pesan.",
    "help": "<b>🎧 PUSAT BANTUAN</b>\n\nPilih kategori bantuan yang kamu perlukan.",
    "profile": "<b>👤 PROFIL SAYA</b>",
    "fileshare": "<b>📁 FILE SHARE</b>\n\nBagikan file melalui tautan pribadi.",
    "history": "<b>📦 RIWAYAT PESANAN</b>",
    "about": "✨ <b>ABOUT XUAN FILE SHARE</b>\nLayanan digital Xuan File Share.",
    "order": "📦 <b>DETAIL PESANAN</b>",
    "payment": "💳 <b>INSTRUKSI PEMBAYARAN</b>\nOrder: {ORDER_ID}\nTotal: {PRICE}\nSilakan selesaikan pembayaran sesuai instruksi QRIS.",
    "paid": "✅ <b>PEMBAYARAN BERHASIL</b>\nOrder: {ORDER_ID}\nProduk: {PRODUCT_NAME}\nTotal: {PRICE}\nStatus: {STATUS}",
    "pending": "⏳ <b>PEMBAYARAN PENDING</b>\nOrder: {ORDER_ID}\nStatus: {STATUS}",
    "failed": "❌ <b>PEMBAYARAN GAGAL</b>\nOrder: {ORDER_ID}\nStatus: {STATUS}",
    "testi": "⭐ <b>TESTIMONIAL</b>\nTerima kasih telah order di Xuan File Share!",
    "broadcast": "📢 <b>INFORMASI UNTUK {NAME}</b>\n{MESSAGE}",
}
LABELS = {
    "sample":"SAMPLE PRODUK", "restock":"NOTIFIKASI STOK",
    "bulkvip":"BORONG VIP","preview":"PREVIEW","cart":"KERANJANG","checkout":"CHECKOUT",
    "categories":"KATEGORI","filter":"FILTER","search":"PENCARIAN",
    "profile":"PROFIL", "fileshare":"FILE SHARE", "history":"RIWAYAT",
    "welcome":"WELCOME TEXT", "listvip":"LIST VIP TEXT", "help":"HELP TEXT",
    "about":"ABOUT TEXT", "order":"ORDER TEXT", "payment":"PAYMENT TEXT",
    "paid":"PAID TEXT", "pending":"PENDING TEXT", "failed":"FAILED TEXT",
    "testi":"TESTIMONIAL TEXT", "broadcast":"BROADCAST TEXT",
}
COMMANDS = {
    "setwelcometxt":"welcome", "setlistviptxt":"listvip", "sethelptxt":"help",
    "setabouttxt":"about", "setordertxt":"order", "setpaymenttxt":"payment",
    "setpaidtxt":"paid", "setpendingtxt":"pending", "setfailedtxt":"failed",
    "settestitxt":"testi", "setbroadcasttxt":"broadcast",
}
RESET_COMMANDS = {"resetwelcometxt":"welcome", "resetlistviptxt":"listvip"}

def _admin(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)

def _private(update):
    return bool(update.effective_chat and update.effective_chat.type == "private")

def get_text(key):
    if key not in DEFAULTS:
        raise KeyError(key)
    try:
        value = db.get_setting("txt_" + key, DEFAULTS[key])
        if key == "welcome" and value == "Halo, {NAME}! ✨\nSilahkan lanjut ke menu selanjutnya untuk list ataupun borong VIP 🛍️":
            return DEFAULTS[key]
        return value
    except sqlite3.OperationalError as exc:
        # Some isolated module tests initialize the district schema without the
        # shared settings migration; the shipped bot initializes storage first.
        if "no such table: settings" in str(exc).lower():
            return DEFAULTS[key]
        raise

def set_text(key, value):
    if key not in DEFAULTS:
        raise KeyError(key)
    validate_text(value)
    db.set_setting("txt_" + key, value)
    db.set_setting("txt_entities_" + key, "[]")
    db.set_setting("txt_rich_" + key, "")


def set_rich_text(key, value, entities=()):
    """Persist rich HTML and original Telegram entity metadata atomically."""
    if key not in DEFAULTS:
        raise KeyError(key)
    validate_text(value)
    with db.connection() as conn:
        for setting_key, setting_value in (
            ("txt_" + key, value),
            ("txt_entities_" + key, entities_json(entities)),
            ("txt_rich_" + key, ""),
        ):
            conn.execute(
                """INSERT INTO settings(key,value) VALUES(?,?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=CURRENT_TIMESTAMP""",
                (setting_key, setting_value),
            )


def get_entities(key):
    if key not in DEFAULTS:
        raise KeyError(key)
    import json
    try:
        value = json.loads(db.get_setting("txt_entities_" + key, "[]") or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []

def reset_text(key):
    if key not in DEFAULTS:
        raise KeyError(key)
    set_text(key, DEFAULTS[key])

def reset_all():
    # One SQLite transaction prevents a partially reset template collection.
    with db.connection() as conn:
        conn.executemany(
            """INSERT INTO settings(key,value) VALUES(?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=CURRENT_TIMESTAMP""",
            [
                item
                for key, value in DEFAULTS.items()
                for item in (("txt_" + key, value), ("txt_entities_" + key, "[]"), ("txt_rich_" + key, ""))
            ],
        )

class _HTMLValidator(HTMLParser):
    ALLOWED = {"b","strong","i","em","u","s","del","code","pre","a","blockquote","tg-spoiler","tg-emoji"}
    VOID = set()
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.error = None
    def handle_starttag(self, tag, attrs):
        if tag not in self.ALLOWED:
            self.error = f"Tag HTML <{tag}> tidak didukung Telegram."
            return
        values = dict(attrs)
        if tag == "a":
            if not values.get("href","").startswith(("https://","http://","tg://","mailto:")):
                self.error = "Tag <a> wajib memiliki href URL yang valid."
        if tag == "tg-emoji" and not re.fullmatch(r"\d{5,30}", values.get("emoji-id", "")):
            self.error = "Tag <tg-emoji> wajib memiliki emoji-id Telegram yang valid."
        self.stack.append(tag)
    def handle_startendtag(self, tag, attrs):
        if tag not in self.ALLOWED:
            self.error = f"Tag HTML <{tag}/> tidak didukung Telegram."
    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.error = f"Tag </{tag}> tidak berpasangan atau urutannya salah."
            return
        self.stack.pop()

def validate_text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Teks tidak boleh kosong.")
    if len(value.encode("utf-16-le")) // 2 > MAX_TEXT:
        raise ValueError("Teks melebihi batas Telegram 4096 karakter UTF-16.")
    if re.search(r"<(?!/?(?:b|strong|i|em|u|s|del|code|pre|a|blockquote|tg-spoiler|tg-emoji)(?:\s|>|/))", value, re.I):
        raise ValueError("Karakter < harus ditulis sebagai &lt; atau merupakan tag HTML Telegram yang valid.")
    parser = _HTMLValidator()
    try:
        parser.feed(value)
        parser.close()
    except Exception as exc:
        raise ValueError("Format HTML tidak valid.") from exc
    if parser.error:
        raise ValueError(parser.error)
    if parser.stack:
        raise ValueError("Ada tag HTML yang belum ditutup: " + ", ".join(parser.stack))
    if re.search(r"<[^>]*$", value):
        raise ValueError("Tag HTML tidak lengkap.")
    return value

def render_text(key, user=None, bot=None, context=None):
    """Render known placeholders; unknown or contextless tags become safe fallback text."""
    return render_html(get_text(key), user, bot, context, key)


def render_html(raw, user=None, bot=None, context=None, key=None):
    values = _placeholder_values(user, bot, context)
    uid = getattr(user, "id", None) or (user.get("user_id") or user.get("id") if isinstance(user, dict) else None)
    name = html.escape(values["NAME"])
    values["MENTION"] = f'<a href="tg://user?id={int(uid)}">{name}</a>' if uid else name
    if key == "welcome" and raw == DEFAULTS[key]:
        from telegram_tables import build_two_column_table
        table = build_two_column_table("AKUN", "INFO", [
            ("USER ID", values["ID"]), ("STATUS", values["VIP_COUNT"] + " VIP"),
            ("SALDO", "Rp" + values["CASHBACK_BALANCE"]),
        ], max_width=31)
        values["ACCOUNT"] = table
        if (context or {}).get("unverified"):
            raw += "\n\nSebagian VIP belum dapat diperiksa."
    def replace(match):
        key = match[1]
        if key not in values:
            return "Tidak tersedia" if key.isupper() else match[0]
        return values[key] if key in {"MENTION", "ACCOUNT"} else html.escape(values[key])
    return re.sub(r"\{([a-zA-Z_]+)\}", replace, raw)


def _kb(rows):
    return build_keyboard([[InlineKeyboardButton(text, callback_data=PREFIX+action) for text, action in row] for row in rows])

def _menu():
    rows = [[(LABELS[k], "view:"+k)] for k in DEFAULTS]
    rows += [[("VIEW ALL TEXT", "all")], [("RESET TEXT", "reset")], [("BACK TO ADMIN PANEL", "panel")]]
    return _kb(rows)

async def _begin(update, context, key):
    if not _admin(update) or not _private(update):
        await update.effective_message.reply_text("⛔ SET TXT hanya untuk admin melalui chat pribadi.")
        return
    if context.user_data.get("product_admin_session"):
        await update.effective_message.reply_text("Selesaikan atau batalkan edit produk yang sedang berjalan sebelum mengedit SET TXT.")
        return
    context.user_data[SESSION_KEY] = {"key":key, "admin_id":update.effective_user.id, "created_at":time.time()}
    await update.effective_message.reply_text(
        f"<b>{LABELS[key]}</b>\n\nKonfigurasi lama tetap aktif sampai kamu menekan SAVE.\nKirim satu pesan Telegram dengan formatting, tautan, tabel, atau custom emoji. Bot akan menampilkan preview. Kirim /cancel untuk membatalkan.",
        parse_mode=ParseMode.HTML,
        reply_markup=_kb([[("CANCEL","cancel")]])
    )

async def _command(update, context):
    key = COMMANDS[update.effective_message.text.split()[0].lstrip("/").split("@")[0].lower()]
    await _begin(update, context, key)

async def _reset_command(update, context):
    if not _admin(update) or not _private(update):
        await update.effective_message.reply_text("⛔ Khusus admin melalui chat pribadi.")
        return
    key = RESET_COMMANDS[update.effective_message.text.split()[0].lstrip("/").split("@")[0].lower()]
    reset_text(key)
    await update.effective_message.reply_text(f"✅ {LABELS[key]} berhasil dikembalikan ke default.")

async def reset_all_command(update, context):
    if not _admin(update) or not _private(update):
        await update.effective_message.reply_text("⛔ Khusus admin melalui chat pribadi.")
        return
    reset_all()
    await update.effective_message.reply_text("✅ Seluruh konfigurasi teks berhasil dikembalikan ke default.")

async def list_command(update, context):
    if not _admin(update) or not _private(update):
        await update.effective_message.reply_text("⛔ Khusus admin melalui chat pribadi.")
        return
    lines = [f"• {LABELS[k]} — {'CUSTOM' if get_text(k) != DEFAULTS[k] else 'DEFAULT'}" for k in DEFAULTS]
    await update.effective_message.reply_text("📝 <b>SET TXT MANAGEMENT</b>\n" + "\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=_kb([[("OPEN SET TXT","menu")]]))

async def about_command(update, context):
    if get_native_rich_message("about"):
        return await send_template_message(context.bot, update.effective_chat.id, "about", update.effective_user)
    await update.effective_message.reply_text(
        render_text("about", user=update.effective_user, bot=context.bot),
        parse_mode=ParseMode.HTML,
    )

async def cancel_command(update, context):
    import sin_support

    store_change = context.user_data.pop("store_change", None)
    if context.user_data.pop("sin_pending_banner", None) or store_change:
        return await update.effective_message.reply_text("Perubahan toko dibatalkan.")
    if sin_support.current(update):
        sin_support.clear(update)
        await update.effective_message.reply_text("Laporan dibatalkan.")
        return
    if context.user_data.pop(SESSION_KEY, None):
        await update.effective_message.reply_text("Pengaturan teks dibatalkan.")
    else:
        await update.effective_message.reply_text("Tidak ada sesi SET TXT yang aktif.")

def append_rich_message(pending, text, entities=()):
    """Append a Telegram message to the current SET TXT article draft."""
    import json

    previous_text = str(pending.get("draft_source", "") or "")
    previous_entities = pending.get("draft_source_entities", [])
    if isinstance(previous_entities, str):
        try:
            previous_entities = json.loads(previous_entities)
        except (TypeError, ValueError):
            previous_entities = []

    separator = "\n" if previous_text and text else ""
    offset = len((previous_text + separator).encode("utf-16-le")) // 2
    shifted = []
    for entity in serialize_entities(entities):
        item = dict(entity)
        item["offset"] = int(item.get("offset", 0)) + offset
        shifted.append(item)

    combined_text = previous_text + separator + str(text or "")
    combined_entities = list(previous_entities) + shifted
    pending["draft_source"] = combined_text
    pending["draft_source_entities"] = combined_entities
    prefix = str(pending.get("draft_prefix_html", "") or "")
    rendered = message_to_html(combined_text, combined_entities)
    pending["draft"] = prefix + ("\\n" if prefix and rendered else "") + rendered
    pending["draft_entities"] = entities_json(combined_entities)
    return pending["draft"]


def append_rich_article(pending, article_html):
    """Append one native Telegram article while retaining earlier draft content."""
    previous = str(pending.get("draft", "") or "")
    if previous:
        pending["draft_prefix_html"] = previous
    else:
        pending["draft_prefix_html"] = ""
    pending["draft_source"] = ""
    pending["draft_source_entities"] = []
    pending["draft_entities"] = "[]"
    prefix = pending["draft_prefix_html"]
    pending["draft"] = prefix + ("\\n" if prefix else "") + article_html
    pending["draft_has_native_article"] = True
    return pending["draft"]



def get_native_rich_message(key):
    """Load the native Telegram RichMessage JSON stored for a template."""
    if key not in DEFAULTS:
        raise KeyError(key)
    try:
        raw = db.get_setting("txt_rich_" + key, "") or ""
    except sqlite3.OperationalError as exc:
        if "no such table: settings" in str(exc).lower():
            return None
        raise
    if not raw:
        return None
    import json
    try:
        payload = json.loads(raw)
        return payload if isinstance(payload, dict) and isinstance(payload.get("blocks"), list) else None
    except (TypeError, ValueError):
        log.exception("Invalid stored native RichMessage key=%s", key)
        return None


def set_native_rich_message(key, payload):
    """Persist the original structured Telegram RichMessage without HTML conversion."""
    if key not in DEFAULTS:
        raise KeyError(key)
    import json
    from rich_text_engine import clone_rich_message
    native = clone_rich_message(payload)
    encoded = json.dumps(native, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 128 * 1024:
        raise ValueError("Artikel Rich Message melebihi batas penyimpanan template.")
    with db.connection() as conn:
        conn.execute(
            """INSERT INTO settings(key,value) VALUES(?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=CURRENT_TIMESTAMP""",
            ("txt_rich_" + key, encoded),
        )


def _placeholder_values(user=None, bot=None, context=None):
    user = user or {}
    def attr(name):
        return getattr(user, name, None) if not isinstance(user, dict) else user.get(name)
    first = str(attr("first_name") or "Pengguna")
    last = str(attr("last_name") or "")
    full = (first + (" " + last if last else "")).strip()
    user_id = attr("id") or attr("user_id")
    bot_name = getattr(bot, "first_name", None) or "Xuan File Share"
    bot_username = getattr(bot, "username", None)
    if not bot_username:
        from bot import BOT_USERNAME
        bot_username = BOT_USERNAME or "Tidak tersedia"
    now = datetime.now(ZoneInfo("Asia/Jakarta"))
    values = {
        "NAME": full, "FIRST_NAME": first, "LAST_NAME": last or "Tidak tersedia",
        "USERNAME": str(attr("username") or "Tidak tersedia").lstrip("@"),
        "MENTION": full, "ID": str(user_id or "Tidak tersedia"),
        "USER_ID": str(user_id or "Tidak tersedia"), "BOT_NAME": str(bot_name),
        "BOT_USERNAME": str(bot_username).lstrip("@"),
        "DATE": now.strftime("%d-%m-%Y"), "TIME": now.strftime("%H:%M:%S"),
        "DATETIME": now.strftime("%d-%m-%Y %H:%M:%S"),
        "ORDER_ID": "Tidak tersedia", "PRODUCT_NAME": "Tidak tersedia",
        "PRICE": "Tidak tersedia", "STATUS": "Tidak tersedia", "MESSAGE": "",
        "VIP_COUNT": "0", "CASHBACK_BALANCE": "0",
    }
    for tag in ("ORDER_ID","PRODUCT_NAME","PRICE","STATUS","MESSAGE","VIP_COUNT","CASHBACK_BALANCE"):
        value = (context or {}).get(tag.lower())
        if value is not None:
            values[tag] = str(value)
    values.update(FULL_NAME=full, GREETING=greeting(now))
    values.update({key.lower(): value for key, value in values.items()})
    values["username"] = str(attr("username") or "-").lstrip("@")
    return values


async def send_native_rich_message(bot, chat_id, payload, reply_markup=None):
    """Call Telegram Bot API sendRichMessage directly, preserving the native block tree."""
    import aiohttp
    from rich_text_engine import clone_rich_message
    data = {"chat_id": chat_id, "rich_message": clone_rich_message(payload)}
    if reply_markup is not None:
        data["reply_markup"] = reply_markup.to_dict() if hasattr(reply_markup, "to_dict") else reply_markup
    token = getattr(bot, "token", None)
    if not token:
        raise RuntimeError("Bot token tidak tersedia untuk sendRichMessage.")
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(f"https://api.telegram.org/bot{token}/sendRichMessage", json=data) as response:
            result = await response.json(content_type=None)
            if response.status == 429:
                from telegram.error import RetryAfter
                raise RetryAfter(int((result.get("parameters") or {}).get("retry_after", 30)))
            if response.status == 403:
                from telegram.error import Forbidden
                raise Forbidden("Bot tidak dapat mengirim artikel ke chat ini.")
            if response.status >= 400 or not result.get("ok"):
                description = result.get("description", f"HTTP {response.status}")
                raise RuntimeError(f"Telegram sendRichMessage gagal: {description}")
            return result.get("result")


def page_text(key, user=None, bot=None, context=None):
    """Editable HTML representation of a stored native template."""
    from rich_text_engine import render_rich_message
    native = get_native_rich_message(key)
    if native:
        try:
            return rich_message_to_html(render_rich_message(native, _placeholder_values(user, bot, context)))
        except ValueError:
            log.warning("Cannot render native template for page %s", key)
    return render_text(key, user, bot, context)


class _PageFragment(HTMLParser):
    """Convert the bot's dynamic HTML suffix into RichText. Never parse admin blocks."""

    tags = {
        "b": "bold",
        "i": "italic",
        "u": "underline",
        "code": "code",
        "s": "strikethrough",
        "tg-spoiler": "spoiler",
        "a": "url",
        "strong": "bold",
        "em": "italic",
    }

    def __init__(self):
        super().__init__()
        self.nodes = []
        self.stack = [self.nodes]

    def handle_starttag(self, tag, attrs):
        if tag in self.tags:
            node = {"type": self.tags[tag], "text": []}
            if tag == "a":
                node["url"] = dict(attrs).get("href", "")
            self.stack[-1].append(node)
            self.stack.append(node["text"])

    def handle_endtag(self, tag):
        if tag in self.tags and len(self.stack) > 1:
            self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].append(data)


async def send_template_message(
    bot,
    chat_id,
    key,
    user=None,
    context=None,
    reply_markup=None,
    *,
    banner_key=None,
    extra="",
    native=None,
    banner_id=None,
):
    """Send the template and its keyboard as one message, preserving native RichMessage blocks."""
    from rich_text_engine import render_rich_message

    if native is None:
        native = get_native_rich_message(key)
    if native is not None:
        payload = render_rich_message(native, _placeholder_values(user, bot, context))
        if extra and extra.strip():
            # Extra page copy must be part of this same native message, never a
            # second text message that separates the editable content from its buttons.
            fragment = _PageFragment()
            fragment.feed(extra.strip())
            fragment.close()
            if fragment.nodes:
                nodes = fragment.nodes
                payload["blocks"].append(
                    {"type": "paragraph", "text": nodes[0] if len(nodes) == 1 else nodes}
                )
        if banner_key or key == "welcome":
            from sin_banners import get_banner
            from telegram.error import BadRequest

            banner = get_banner(banner_key or key, banner_id)
            if banner:
                try:
                    await bot.send_photo(chat_id=chat_id, photo=banner)
                except BadRequest:
                    log.warning("Banner unavailable for %s", key)
        return await send_native_rich_message(bot, chat_id, payload, reply_markup=reply_markup)
    if key == "welcome" or banner_key:
        from sin_banners import send_page

        return await send_page(
            bot, chat_id, banner_key or key, render_text(key, user, bot, context) + extra, reply_markup
        )
    return await bot.send_message(
        chat_id=chat_id,
        text=render_text(key, user=user, bot=bot, context=context) + extra,
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML,
    )


def _append_native_article(pending, payload):
    from rich_text_engine import clone_rich_message
    native = clone_rich_message(payload)
    current = pending.get("draft_rich_message") or {"blocks": []}
    current = clone_rich_message(current)
    current["blocks"].extend(native["blocks"])
    if len(current["blocks"]) > 500:
        raise ValueError("Draft melebihi batas 500 blok Rich Message.")
    pending["draft_rich_message"] = current
    pending["draft_has_native_article"] = True
    return current


async def text_input(update, context):
    pending = context.user_data.get(SESSION_KEY)
    if not pending:
        return
    if time.time() - float(pending.get("created_at", 0)) > 600:
        context.user_data.pop(SESSION_KEY, None)
        await update.effective_message.reply_text("Sesi SET TXT kedaluwarsa. Jalankan command lagi.")
        return
    if not _admin(update) or not _private(update) or pending.get("admin_id") != update.effective_user.id:
        context.user_data.pop(SESSION_KEY, None)
        return
    message = update.effective_message
    if message is None:
        return
    native_article = get_rich_message_payload(message)
    value = message.text or message.caption or ""
    entities = message.entities or message.caption_entities or ()
    try:
        if native_article is not None:
            native_draft = _append_native_article(pending, native_article)
            pending["created_at"] = time.time()
            key = pending["key"]
            await send_native_rich_message(
                context.bot, message.chat_id, native_draft,
                reply_markup=_kb([[( "SAVE", "save:" + key ), ( "CANCEL", "cancel" )]])
            )
            return
        elif value:
            rich_html = append_rich_message(pending, value, entities)
        else:
            await message.reply_text(
                "❌ Pesan ini tidak berisi teks atau artikel Telegram yang dapat dibaca. "
                "Kirim melalui menu Artikel Telegram, lalu tekan Kirim."
            )
            return
        validate_text(rich_html)
    except ValueError as exc:
        await message.reply_text(f"❌ {html.escape(str(exc))}\\nSilakan kirim ulang pesan atau /cancel.")
        return
    key = pending["key"]
    pending["created_at"] = time.time()
    preview = (
        f"<b>PREVIEW — {LABELS[key]}</b>\n\n{rich_html}\n\n"
        "<i>Draft tersusun dari pesan-pesan yang kamu kirim. Kirim pesan tambahan untuk melanjutkan, "
        "SAVE untuk menerapkan, atau CANCEL untuk membuang seluruh draft.</i>"
    )
    try:
        await message.reply_text(
            preview,
            parse_mode=ParseMode.HTML,
            reply_markup=_kb([[( "SAVE", "save:" + key ), ( "CANCEL", "cancel" )]]),
            disable_web_page_preview=True,
        )
    except Exception:
        log.exception("SET TXT preview failed key=%s", key)
        await message.reply_text("❌ Preview gagal dikirim. Periksa panjang dan format pesan, lalu kirim ulang atau /cancel.")

async def callback(update, context):
    q = update.callback_query
    if not _admin(update) or not _private(update) or not q.message or q.message.chat_id != q.from_user.id:
        await q.answer("Admin private chat only.", show_alert=True)
        return
    action = q.data[len(PREFIX):]
    if action.startswith(("view:", "edit:")) and context.user_data.get("product_admin_session"):
        await q.answer("Selesaikan atau batalkan edit produk terlebih dahulu.", show_alert=True)
        return
    await q.answer()
    if action.startswith("save:"):
        key = action.split(":", 1)[1]
        pending = context.user_data.get(SESSION_KEY) or {}
        if key not in DEFAULTS or pending.get("key") != key or pending.get("admin_id") != q.from_user.id or not (pending.get("draft") or pending.get("draft_rich_message")):
            await q.edit_message_text("Draft tidak ditemukan atau sesi sudah berakhir.", reply_markup=_menu())
            return
        try:
            import json
            if pending.get("draft_rich_message"):
                set_native_rich_message(key, pending["draft_rich_message"])
            else:
                set_rich_text(key, pending["draft"], json.loads(pending.get("draft_entities", "[]")))
        except (ValueError, TypeError) as exc:
            await q.edit_message_text(f"❌ Gagal menyimpan: {html.escape(str(exc))}", reply_markup=_menu())
            context.user_data.pop(SESSION_KEY, None)
            return
        context.user_data.pop(SESSION_KEY, None)
        await q.edit_message_text(f"✅ <b>{LABELS[key]} BERHASIL DISIMPAN</b>\nNative Telegram Rich Message dan struktur tabel telah disimpan.", parse_mode=ParseMode.HTML, reply_markup=_menu())
    elif action == "menu":
        await q.edit_message_text("<b>📝 SET TXT MANAGEMENT</b>\nPilih template:", reply_markup=_menu(), parse_mode=ParseMode.HTML)
    elif action == "panel":
        await q.edit_message_text("<b>XUAN FILE SHARE — ADMIN CONTROL CENTER</b>\nPilih modul.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("MAIN MENU", callback_data="xap:home")]]), parse_mode=ParseMode.HTML)
    elif action == "cancel":
        context.user_data.pop(SESSION_KEY, None)
        await q.edit_message_text("Pengeditan teks dibatalkan.", reply_markup=_menu())
    elif action.startswith("view:"):
        key = action.split(":",1)[1]
        if key not in DEFAULTS:
            await q.edit_message_text("Template tidak dikenal.", reply_markup=_menu())
            return
        context.user_data[SESSION_KEY] = {"key":key,"admin_id":q.from_user.id,"created_at":time.time()}
        current = get_text(key)
        await q.edit_message_text(f"<b>{LABELS[key]}</b>\n\n<pre>{html.escape(current[:3500])}</pre>", reply_markup=_kb([[("EDIT TEXT","edit:"+key)],[("BACK","menu"),("CANCEL","cancel")]]), parse_mode=ParseMode.HTML)
    elif action.startswith("edit:"):
        key = action.split(":",1)[1]
        if key not in DEFAULTS:
            await q.edit_message_text("Template tidak dikenal.", reply_markup=_menu())
            return
        context.user_data[SESSION_KEY] = {"key":key,"admin_id":q.from_user.id,"created_at":time.time()}
        await q.edit_message_text(f"Kirim satu pesan Telegram untuk <b>{LABELS[key]}</b>. Gunakan formatting Telegram, tautan, tabel, atau custom emoji. Bot akan menampilkan preview sebelum disimpan.\n/cancel untuk membatalkan.", parse_mode=ParseMode.HTML, reply_markup=_kb([[("CANCEL","cancel")]]))
    elif action == "all":
        await q.edit_message_text(
            "📝 <b>ALL TEXT TEMPLATES</b>\nSeluruh konfigurasi dikirim dalam pesan terpisah agar tidak terpotong.",
            parse_mode=ParseMode.HTML,
            reply_markup=_kb([[("BACK", "menu")]]),
        )
        for key in DEFAULTS:
            value = get_text(key)
            chunks = [value[index:index + 500] for index in range(0, len(value), 500)] or [""]
            for index, chunk in enumerate(chunks, 1):
                heading = f"<b>{LABELS[key]}</b>"
                if len(chunks) > 1:
                    heading += f" — bagian {index}/{len(chunks)}"
                await q.message.reply_text(
                    heading + "\n<pre>" + html.escape(chunk) + "</pre>",
                    parse_mode=ParseMode.HTML,
                )
    elif action == "reset":
        await q.edit_message_text(
            "<b>RESET TEXT</b>\nPilih konfigurasi yang ingin dikembalikan ke default.",
            parse_mode=ParseMode.HTML,
            reply_markup=_kb(
                [[("RESET ALL TEXT", "reset:all")]]
                + [[("RESET " + LABELS[key], "reset:" + key)] for key in DEFAULTS]
                + [[("CANCEL", "menu")]]
            ),
        )
    elif action.startswith("reset:"):
        target = action.split(":", 1)[1]
        if target == "all":
            reset_all()
            message = "✅ Seluruh teks berhasil di-reset ke default."
        elif target in DEFAULTS:
            reset_text(target)
            message = f"✅ {LABELS[target]} berhasil di-reset ke default."
        else:
            message = "Pilihan reset tidak valid."
        context.user_data.pop(SESSION_KEY, None)
        await q.edit_message_text(message, reply_markup=_menu())
    else:
        await q.edit_message_text("Aksi tidak dikenal.", reply_markup=_menu())

def register(application):
    for command, key in COMMANDS.items():
        application.add_handler(CommandHandler(command, _command))
    for command in RESET_COMMANDS:
        application.add_handler(CommandHandler(command, _reset_command))
    application.add_handler(CommandHandler("resetalltxt", reset_all_command))
    application.add_handler(CommandHandler("settxt", list_command))
    application.add_handler(CommandHandler("about", about_command))
    application.add_handler(CommandHandler("cancel", cancel_command))
    application.add_handler(CallbackQueryHandler(callback, pattern=r"^settxt:"))
    # Keep SET TXT input in its own later handler group. The admin panel's broad
    # text handler is registered first in group=2 and otherwise consumes every
    # private text update before this handler can persist the template.
    # Native Telegram Article messages may have Message.rich_message without Message.text.
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, text_input), group=4)
