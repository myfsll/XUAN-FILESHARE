"""SIN-HUB private menu. Read-only navigation carries its page and origin in callbacks."""
import asyncio
import html
import logging
import re
import sqlite3
from types import SimpleNamespace

from telegram import InlineKeyboardMarkup, InlineKeyboardButton
from telegram.error import TelegramError, TimedOut, RetryAfter
from telegram.ext import CommandHandler, CallbackQueryHandler, MessageHandler, filters

import bot
import set_txt
import sin_banners as banners
import sin_district as shop
import sin_fileshare_db as db
import sin_support as support
from keyboard_layout import (action, build_two_column_keyboard, build_adaptive_keyboard,
                             build_single_column_keyboard, build_keyboard, navigation, pagination)
from sin_ui import DENIED, ERROR, EXPIRED, full_name, indicator, page_bounds, rupiah, timestamp, username

log = logging.getLogger(__name__)


def keyboard():
    rows = list(build_two_column_keyboard([
        action("👑 LIST VIP", "district:listvip", "success"),
        action("🛒 BORONG VIP", "district:bulk_vip", "success"),
        action("👤 PROFIL", "hub:profile"), action("📦 RIWAYAT", "district:history"),
    ]).inline_keyboard)
    return build_keyboard(rows + [[action("💬 HELP / CUSTOMER SERVICE", "district:help")]])


def summary(uid):
    """One joined row per order. Unsettled and late payments never inflate spending."""
    with db.connection() as conn:
        return dict(conn.execute("""WITH history AS (
            SELECT o.total, o.status, p.status='paid' AND o.status IN
                ('paid','preparing','delivering','delivery_failed','completed') AS settled
            FROM district_orders o LEFT JOIN payment_orders p
              ON p.order_ref=o.order_ref AND p.user_id=o.user_id AND p.trx_id=o.payment_trx_id
            WHERE o.user_id=?
        ) SELECT COUNT(*) AS orders, COUNT(CASE WHEN settled THEN 1 END) AS paid,
            COALESCE(SUM(CASE WHEN settled THEN total ELSE 0 END),0) AS spending,
            COUNT(CASE WHEN status IN ('awaiting_payment','cancellation_requested') THEN 1 END) AS pending
            FROM history""", (uid,)).fetchone())


def invoice_message(uid, mid):
    if not mid:
        return False
    try:
        with db.connection() as conn:
            return bool(conn.execute("""SELECT 1 FROM district_orders WHERE user_id=? AND qris_chat_id=?
                 AND (qris_message_id=? OR payment_message_id=?) LIMIT 1""", (uid, uid, mid, mid)).fetchone())
    except sqlite3.OperationalError as exc:
        if "no such table: district_orders" in str(exc):
            return False
        raise


async def show(update, context, banner, text, markup):
    q = update.callback_query
    edit = bool(q and not invoice_message(update.effective_user.id, q.message.message_id))
    return await banners.render_page(update, context, banner, text, markup, edit=edit)


async def template_page(update, context, key, markup, info=None, extra=""):
    user = update.effective_user
    banner = "support" if key == "help" else key
    if not set_txt.get_native_rich_message(key):
        text = set_txt.render_text(key, user, context.bot, info)
        return await show(update, context, banner, text + extra, markup)
    # Telegram native articles cannot be edited with editMessageText/Caption.
    sent = await set_txt.send_template_message(
        context.bot, user.id, key, user, info, None if extra else markup, banner_key=banner)
    if extra:
        sent = await context.bot.send_message(chat_id=user.id, text=extra.strip(),
                                              parse_mode="HTML", reply_markup=markup)
    q = update.callback_query
    if q and not invoice_message(user.id, q.message.message_id):
        try:
            await q.message.edit_reply_markup(reply_markup=None)
        except TelegramError:
            log.debug("Previous keyboard unavailable")
    return SimpleNamespace(**sent) if isinstance(sent, dict) else sent


async def home(update, context):
    user = update.effective_user
    profile = await bot.welcome_context(context.bot, user.id)
    sent = await template_page(update, context, "welcome", keyboard(), profile)
    if not isinstance(getattr(sent, "message_id", None), int) and update.callback_query:
        sent = update.callback_query.message
    if isinstance(getattr(sent, "message_id", None), int):
        shop.save_menu_message(user.id, user.id, sent.message_id, bool(getattr(sent, "photo", None)))
    return sent


async def profile(update, context):
    user = update.effective_user
    row = db.get_user(user.id) or {}
    stats = await asyncio.to_thread(summary, user.id)
    info = await bot.welcome_context(context.bot, user.id)
    text = (f"\n\n{html.escape(full_name(user))} · {username(user)}\n"
            f"User ID · <code>{user.id}</code>\nBergabung · {timestamp(row.get('first_seen'))}\n\n"
            f"<b>Keanggotaan</b>\n👑 VIP aktif · <b>{info['vip_count']}</b>\n"
            f"💰 Cashback · <b>Rp{info['cashback_balance']}</b>\n\n"
            f"<b>Statistik</b>\nTotal pesanan · {stats['orders']}\n"
            f"Pesanan lunas · {stats['paid']}\nTotal belanja · <b>{rupiah(stats['spending'])}</b>")
    if info.get("unverified"):
        text += "\n\nSebagian keanggotaan belum dapat diperiksa."
    markup = build_keyboard([[action("👑 VIP Saya", "hub:vip:0"), action("📦 Riwayat", "hub:orders:p:0")],
                             [action("💰 Cashback", "hub:cash")],
                             *navigation(refresh="hub:profile")])
    await template_page(update, context, "profile", markup, info, text)


async def membership(update, context, index):
    names, failed = await bot.active_vips(context.bot, update.effective_user.id)
    page, pages = page_bounds(index, len(names))
    text = "<b>👑 VIP SAYA</b>\n\n" + "\n".join("• " + html.escape(n) for n in names[page*5:page*5+5])
    if not names and not failed:
        text += "👑 Kamu belum memiliki VIP aktif."
    if failed:
        text += "\nSebagian keanggotaan belum dapat diperiksa."
    rows = pagination(page, pages, lambda i: f"hub:vip:{i}")
    rows += navigation("hub:profile", f"hub:vip:{page}")
    await show(update, context, "profile", text, InlineKeyboardMarkup(rows))


async def wallet(update, context):
    uid = update.effective_user.id
    balance = bot._cashback_balance_for_user(uid)
    with db.connection() as conn:
        rows = conn.execute("""SELECT kind,amount,created_at FROM cashback_ledger
                   WHERE user_id=? ORDER BY transaction_id DESC LIMIT 5""", (uid,)).fetchall()
    text = f"<b>💰 CASHBACK</b>\n\nSaldo · <b>{rupiah(balance)}</b>\n\n<b>Aktivitas terakhir</b>"
    labels = {"USED": "Dipakai", "EARNED": "Diperoleh", "ADMIN_ADD": "Ditambahkan", "ADMIN_DEDUCT": "Dikurangi"}
    for row in rows:
        text += f"\n{labels.get(row['kind'], 'Penyesuaian')} · {rupiah(row['amount'])}\n{timestamp(row['created_at'])}\n"
    if not rows:
        text += "\nBelum ada aktivitas cashback."
    await show(update, context, "profile", text, InlineKeyboardMarkup(navigation("hub:profile", "hub:cash")))


async def history(update, context, origin="h", index=0):
    user = update.effective_user
    stats = await asyncio.to_thread(summary, user.id)
    page, pages = page_bounds(index, stats["orders"])
    orders = shop.list_user_orders(user.id, limit=5, offset=page * 5)
    text = (f"\n\nTotal pesanan · <b>{stats['orders']}</b>\n"
            f"Lunas · {stats['paid']}    Menunggu · {stats['pending']}\n\n")
    text += "Pilih pesanan untuk melihat detail." if orders else "📭 Kamu belum memiliki riwayat pesanan."
    buttons = [action(f"{indicator(row['status'])} {row['order_ref']} · {rupiah(row['total'])}",
                      f"hub:detail:{origin}:{page}:{row['order_ref']}") for row in orders]
    rows = list(build_single_column_keyboard(buttons).inline_keyboard)
    rows += pagination(page, pages, lambda i: f"hub:orders:{origin}:{i}")
    rows += navigation("hub:profile" if origin == "p" else None, f"hub:orders:{origin}:{page}")
    await template_page(update, context, "history", InlineKeyboardMarkup(rows), extra=text)


async def detail(update, context, origin, page, ref, segment=0, verify=False):
    order = shop.get_order(ref, update.effective_user.id)
    if not order:
        return await show(update, context, "history", DENIED, InlineKeyboardMarkup(navigation()))
    notice = ""
    if verify and order["payment_trx_id"] and order["status"] in {"awaiting_payment", "cancellation_requested"}:
        from payment.kipay import KipayError
        try:
            order = await shop.refresh_order_payment(context.application, ref)
        except (KipayError, TelegramError, ValueError):
            notice = "⚠️ Verifikasi belum berhasil. Berikut status tersimpan.\n\n"
    rows = []
    if order["payment_trx_id"] and order["status"] in {"awaiting_payment", "cancellation_requested"}:
        rows.append([action("💳 Verifikasi KiPay", f"hub:verify:{origin}:{page}:{ref}")])
    rows += navigation(f"hub:orders:{origin}:{page}", f"hub:detail:{origin}:{page}:{ref}")
    text = notice + shop.format_order(order)
    if len(text.encode("utf-16-le")) > 8000:
        # Long receipts keep every line without splitting HTML tags or entities.
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        section, pages = page_bounds(segment, len(plain), 1800)
        text = f"<b>Pesanan · {html.escape(ref)}</b>\n" + html.escape(plain[section*1800:section*1800+1800])
        rows = pagination(section, pages, lambda i: f"hub:part:{origin}:{page}:{i}:{ref}") + rows
    await show(update, context, "history", text, InlineKeyboardMarkup(rows))


async def help_page(update, context, notice=""):
    rows = [[action(label, "hub:report:" + key)] for key, label in support.CATEGORIES.items()]
    rows += [[InlineKeyboardButton("Hubungi admin", url="https://t.me/sinserviceorder")], *navigation()]
    await template_page(update, context, "help", InlineKeyboardMarkup(rows), extra="\n\n" + notice if notice else "")


async def catalog(update, context, mode, index):
    uid = update.effective_user.id
    bulk = mode == "bulk"
    context.user_data["district_cart_mode"] = mode
    with db.connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM district_products WHERE active=1").fetchone()[0]
    page, pages = page_bounds(index, count, 6)
    products = shop.list_products(limit=6, offset=page*6)
    if bulk:
        selected, _, total = shop._cart_totals(uid, mode)
        text = (f"<b>🛒 BORONG VIP</b>\n\nDipilih · {len(selected)} produk\n"
                f"Total · <b>{rupiah(total)}</b>\n\nTekan produk untuk mengubah pilihan.")
        if not products:
            text += "\nBelum ada produk aktif."
    else:
        text = None
    buttons = []
    for product in products:
        pid = product["product_id"]
        picked = bulk and str(pid) in selected
        price = rupiah(product["price"]) if product["stock"] else "Habis"
        name = product["name"]
        label = ("✓ " if picked else "") + (name if len(name) <= 25 else name[:24]+"…") + " · " + price
        route = f"hub:pick:{page}:{pid}:{int(not picked)}" if bulk else f"hub:item:{page}:{pid}"
        buttons.append(action(label, route, "success" if picked or not bulk else "primary"))
    layout = build_single_column_keyboard(buttons) if bulk else build_adaptive_keyboard(buttons, 16)
    rows = list(layout.inline_keyboard)
    rows += pagination(page, pages, lambda i: f"hub:{mode}:{i}")
    if bulk:
        rows += [[action("Kosongkan pilihan", f"hub:clear:{page}", "danger")],
                 [action("Lanjut checkout", "bulk:checkout", "success")]]
    rows += navigation(refresh=f"hub:{mode}:{page}")
    if not bulk:
        note = "Periksa foto sampel dan konfirmasi harga sebelum membayar." if products else "Belum ada produk aktif."
        return await template_page(update, context, "listvip", InlineKeyboardMarkup(rows), extra="\n\n" + note)
    await show(update, context, "bulkvip", text, InlineKeyboardMarkup(rows))


ALIASES = {"district:menu": "home", "district:history": "orders:h:0",
           "district:help": "help", "district:listvip": "listvip:0",
           "district:bulk_vip": "bulk:0", "listvip:back": "home", "bulk:back": "home"}


def allowed(update):
    user = update.effective_user
    if not user or not update.effective_chat or update.effective_chat.id != user.id:
        return False
    if (db.get_user(user.id) or {}).get("is_banned"):
        return False
    return bot.is_admin(update) or db.get_setting("maintenance", "OFF") != "ON"


async def shortcut(update, context, *, orders=False):
    if not allowed(update):
        return await update.effective_message.reply_text(DENIED)
    if not await bot.subscription_gate(update, context):
        return
    support.clear(update)
    if not orders:
        return await profile(update, context)
    return await history(update, context)


async def answer(q, text=None, alert=False):
    try:
        await q.answer(text, show_alert=alert)
    except TelegramError:
        return False
    return True


async def dispatch(update, context):
    q = update.callback_query
    uid = update.effective_user.id
    if (not q.message or q.message.chat_id != uid or q.from_user.id != uid or not allowed(update)):
        return await answer(q, DENIED, True)
    data = q.data or ""
    route = ALIASES.get(data, data.removeprefix("hub:"))
    if data.startswith("district:track:"):
        route = "detail:h:0:" + data.split(":", 2)[2]
    modifying = route.startswith(("pick:", "clear:", "item:", "send:", "stop:", "verify:", "cancel:")) or route == "batch"
    if modifying and invoice_message(uid, q.message.message_id):
        return await answer(q, DENIED, True)
    if route.startswith(("stop:", "send:")):
        draft = support.current(update)
        if not draft or draft["token"] != route.split(":", 1)[1]:
            if await answer(q, EXPIRED, True):
                return await home(update, context)
            return
    if not await answer(q):
        return
    if not route.startswith(("report:", "send:", "stop:")):
        support.clear(update)
    if route == "home":
        return await home(update, context)
    if route == "profile":
        return await profile(update, context)
    if route == "cash":
        return await wallet(update, context)
    if route in {"files", "upload", "batch", "guide"}:
        return await home(update, context)
    if route == "help":
        return await help_page(update, context)
    if route.startswith("report:") and route[7:] in support.CATEGORIES:
        if any(context.user_data.get(key) for key in (
            "set_txt_pending", "product_admin_pending_change", "xap_user_search", "xap_broadcast_input",
            "cashback_rate_input", "cashback_setting_input", "cashback_admin_input",
        )):
            return await help_page(update, context, "Selesaikan input admin sebelum membuat laporan.")
        draft = support.begin(update, route[7:])
        return await show(update, context, "support", *support.prompt(draft))
    if route.startswith("stop:"):
        support.clear(update)
        return await help_page(update, context, "Laporan dibatalkan.")
    if route.startswith("send:"):
        notice = await support.submit(update, context, route[5:])
        return await help_page(update, context, notice)
    if m := re.fullmatch(r"orders:([ph]):([0-9]{1,8})", route):
        return await history(update, context, m[1], int(m[2]))
    if m := re.fullmatch(r"(detail|verify):([ph]):([0-9]{1,8}):([\w-]{1,32})", route, re.ASCII):
        return await detail(update, context, m[2], int(m[3]), m[4], verify=m[1] == "verify")
    if m := re.fullmatch(r"part:([ph]):([0-9]{1,8}):([0-9]{1,6}):([\w-]{1,32})", route, re.ASCII):
        return await detail(update, context, m[1], int(m[2]), m[4], int(m[3]))
    if m := re.fullmatch(r"(vip|listvip|bulk|clear):([0-9]{1,8})", route):
        mode, page = m[1], int(m[2])
        if mode == "vip":
            return await membership(update, context, page)
        if mode == "clear":
            shop.clear_cart(uid, "bulk")
            context.user_data.pop("district_voucher", None)
            mode = "bulk"
        return await catalog(update, context, mode, page)
    if m := re.fullmatch(r"pick:([0-9]{1,8}):([0-9]{1,18}):([01])", route):
        page, pid, desired = int(m[1]), m[2], m[3] == "1"
        # PTB processes these updates serially. A replay sets the same state.
        if (pid in shop.get_cart_items(uid, "bulk")) != desired:
            changed, notice = shop.toggle_cart_item(uid, "bulk", int(pid))
            if changed != desired:
                return await show(update, context, "bulkvip", notice,
                                  InlineKeyboardMarkup(navigation(f"hub:bulk:{page}")))
        return await catalog(update, context, "bulk", page)
    if m := re.fullmatch(r"item:([0-9]{1,8}):([0-9]{1,18})", route):
        return await shop._show_product_confirmation(q, context, int(m[2]), page=int(m[1]))
    if m := re.fullmatch(r"cancel:([0-9]{1,8}):([\w-]{1,24})", route):
        shop.cancel_product_session(m[2], uid)
        return await catalog(update, context, "listvip", int(m[1]))
    await show(update, context, "welcome", EXPIRED, InlineKeyboardMarkup(navigation()))


async def callback(update, context):
    try:
        return await dispatch(update, context)
    except (RetryAfter, TimedOut):
        log.warning("Telegram busy during menu navigation")
    except TelegramError:
        log.exception("Menu unavailable")
        await context.bot.send_message(update.effective_user.id, ERROR,
                                       reply_markup=InlineKeyboardMarkup(navigation()))


async def unknown(update, context):
    await answer(update.callback_query, EXPIRED, True)


def register(app):
    app.add_handler(CommandHandler("profile", shortcut))
    app.add_handler(CommandHandler("reports", support.reports))
    app.add_handler(CallbackQueryHandler(support.reports, pattern=r"^reports:[0-9]{1,8}$"))
    app.add_handler(CallbackQueryHandler(callback, pattern=r"^hub:"))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, support.receive))
