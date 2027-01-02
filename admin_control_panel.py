"""Interactive admin control center for XUAN FILE SHARE.

The panel exposes persistent operations already backed by the project's SQLite
services. Sensitive payment state is read-only: this module never marks an
invoice paid or bypasses gateway/webhook verification.
"""
import html
import logging
import secrets
import time

from telegram import InlineKeyboardMarkup
from keyboard_layout import build_keyboard
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, filters

import sin_fileshare_db as db
from telegram_tables import build_table

log = logging.getLogger("sin-admin-panel")
PREFIX = "xap:"
SESSION = "xap_session"
TIMEOUT = 600

SECTIONS = {
    "products": ("PRODUCT MANAGEMENT", ["List products", "Search products", "Product details"]),
    "categories": ("CATEGORY MANAGEMENT", ["Category schema is not present in this branch; use the existing product catalogue categories where available."]),
    "orders": ("ORDER MANAGEMENT", ["View order records", "Payment state is gateway-controlled; no manual PAID action is exposed."]),
    "payments": ("PAYMENT SETTINGS", ["View recent payment records", "Payment credentials are environment-only and never echoed in chat."]),
    "users": ("USER MANAGEMENT", ["List users", "Search user", "Block user", "Unblock user"]),
    "broadcast": ("BROADCAST MANAGEMENT", ["Create text broadcast", "Preview and confirm before delivery", "View latest broadcast statistics"]),
    "files": ("FILE MANAGEMENT", ["List files", "Search files", "File detail"]),
    "promo": ("PROMO & DISCOUNT", ["Voucher management is exposed only where the existing store schema/service supports it."]),
    "testimonial": ("TESTIMONIAL SETTINGS", ["View persisted testimonial settings and delivery logs"]),
    "commands": ("BOT COMMAND SETTINGS", ["Command registration is currently code-defined; this panel does not pretend database flags disable handlers."]),
    "help": ("HELP & INFORMATION", ["View help center entry point"]),
    "channels": ("CHANNEL SETTINGS", ["List required channels", "Set log channel", "Validate channel access"]),
    "config": ("BOT CONFIGURATION", ["Toggle maintenance mode", "Toggle content protection"]),
    "security": ("SECURITY SETTINGS", ["View configured admins (environment ADMIN_IDS)", "Role editing requires a persistent admin-role migration."]),
    "logs": ("SYSTEM LOGS", ["View recent delivery and broadcast records"]),
    "backup": ("BACKUP & DATABASE", ["Database integrity check", "Database statistics", "Create database backup"]),
}

def _authorized(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)

def _private(update):
    chat = update.effective_chat
    return bool(chat and chat.type == "private")

async def _deny(update, query=False):
    if not _authorized(update) or not _private(update):
        if query and update.callback_query:
            await update.callback_query.answer("Admin private chat only.", show_alert=True)
        elif update.effective_message:
            await update.effective_message.reply_text("⛔ Admin Panel hanya tersedia untuk admin melalui chat pribadi.")
        return True
    return False

def _btn(label, action):
    return InlineKeyboardButton(label, callback_data=PREFIX + action)

def _kb(rows):
    return build_keyboard([[ _btn(label, action) for label, action in row ] for row in rows])

def _main_keyboard():
    # Exactly six top-level modules; SET TXT and Cashback are nested in config.
    return _kb([
        [("📦 PRODUCT MANAGE", "products")],
        [("🛒 ORDER MANAGE", "orders")],
        [("💳 PAYMENT SETTINGS", "payments")],
        [("👥 USER MANAGE", "users")],
        [("📢 BROADCAST MANAGE", "broadcast")],
        [("⚙️ BOT CONFIGURATION", "config")],
    ])

def _back():
    return _kb([[("BACK", "home"), ("MAIN MENU", "home")]])

def _section_keyboard(section):
    menus = {
        "products": [
            [("📦 OPEN PRODUCT CATALOG", "product_list")],
            [("PRODUCT FILES", "files")],
        ],
        "orders": [[("📋 VIEW RECENT ORDERS", "order_list")]],
        "payments": [[("💳 PAYMENT HISTORY", "payment_list")]],
        "users": [
            [("👥 VIEW ALL USERS", "user_list")],
            [("🔎 SEARCH USER BY ID", "user_search")],
            [("📊 USER STATISTICS", "user_stats")],
        ],
        "broadcast": [
            [("✍️ CREATE TEXT BROADCAST", "broadcast_create")],
            [("📜 BROADCAST HISTORY", "broadcast_history")],
        ],
        "config": [
            [("📝 SET TXT MANAGEMENT", "set_txt")],
            [("👛 CASHBACK MANAGEMENT", "cashback")],
            [("⚙️ GENERAL SETTINGS", "config_settings")],
            [("CHANNEL SETTINGS", "channels")],
            [("SYSTEM LOGS", "logs")],
            [("BACKUP & DATABASE", "backup")],
        ],
    }
    return _kb(menus.get(section, []) + [[("BACK", "home"), ("MAIN MENU", "home")]])

def _stats_text():
    s = db.dashboard_stats()
    return ("<b>XUAN FILE SHARE — DASHBOARD</b>\n\n"
            f"Users: <b>{s['users']}</b> (aktif 30 hari: {s['active_users']})\n"
            f"Files: <b>{s['files']}</b>\nBatches aktif: <b>{s['batches']}</b>\n"
            f"Successful deliveries: <b>{s['deliveries']}</b>\n"
            f"Storage terdaftar: <b>{s['storage_bytes']:,} bytes</b>\n"
            f"Maintenance: <b>{html.escape(db.get_setting('maintenance','OFF'))}</b>\n"
            f"Content protection: <b>{html.escape(db.get_setting('protect_content','OFF'))}</b>")

async def open_panel(update, context):
    if await _deny(update): return
    await update.effective_message.reply_text(
        "<b> XUAN FILE SHARE — ADMIN CONTROL CENTER</b>\nPilih modul yang ingin dikelola.",
        reply_markup=_main_keyboard(), parse_mode="HTML")

async def _render(query, context, action):
    if action in {"home", "dashboard"}:
        await query.edit_message_text(
            "<b>XUAN FILE SHARE — ADMIN CONTROL CENTER</b>\nPilih salah satu modul utama.",
            reply_markup=_main_keyboard(), parse_mode="HTML")
        return
    if action == "close":
        await query.edit_message_text("Admin Panel ditutup.")
        return
    if action == "cashback":
        import cashback
        await query.edit_message_text("<b>👛 CASHBACK MANAGEMENT</b>\nPilih tindakan pengelolaan wallet:", reply_markup=cashback.panel_keyboard(), parse_mode="HTML")
        return
    if action == "set_txt":
        import set_txt
        await query.edit_message_text(
            "<b>📝 SET TXT MANAGEMENT</b>\nPilih jenis teks yang ingin dikelola.",
            reply_markup=set_txt._menu(), parse_mode="HTML")
        return
    if action in {"products", "orders", "payments", "users", "broadcast", "config"}:
        titles = {
            "products": "PRODUCT MANAGE",
            "orders": "ORDER MANAGE",
            "payments": "PAYMENT SETTINGS",
            "users": "USER MANAGE",
            "broadcast": "BROADCAST MANAGE",
            "config": "BOT CONFIGURATION",
        }
        await query.edit_message_text(
            "<b>" + titles[action] + "</b>\nPilih pengaturan atau tindakan:",
            reply_markup=_section_keyboard(action), parse_mode="HTML")
        return
    if action == "products_legacy":
        import sin_district
        rows = sin_district.list_products_for_admin(20) if hasattr(sin_district, "list_products_for_admin") else []
        if rows:
            body = "\n".join(f"#{r['product_id']} {html.escape(r['name'])} — Rp{int(r['price']):,} — {'ACTIVE' if r['active'] else 'INACTIVE'}" for r in rows)
        else:
            body = "Gunakan panel katalog produk yang sudah ada: /products dan /addproduct. Modul produk tetap memakai database district_products."
        await query.edit_message_text("<b>PRODUCT MANAGEMENT</b>\n\n"+body, reply_markup=_kb([[("OPEN PRODUCT LIST", "product_list")],[("MAIN MENU","home")]]), parse_mode="HTML")
        return
    if action == "product_list":
        # Reuse the existing product-admin session, callback and audit workflow.
        import sin_product_admin
        await sin_product_admin._show_list(query.message, context, page=0, edit=True)
        return
    if action == "user_list":
        rows = db.list_users(20, 0)
        buttons = [[("🔎 SEARCH USER BY ID", "user_search")]]
        table = build_table(["USER ID", "USERNAME", "STATUS"], [
            (user["user_id"], "@" + (user["username"] or "-"),
             "BANNED" if user["is_banned"] else "ACTIVE") for user in rows
        ])
        for user in rows:
            buttons.append([(f"VIEW {user['user_id']}", f"user_view:{user['user_id']}")])
        buttons.append([("BACK", "users")])
        await query.edit_message_text("<b>USER MANAGEMENT</b>\\n" + table,
                                      reply_markup=_kb(buttons), parse_mode="HTML")
        return
    if action == "user_search":
        context.user_data["xap_user_search"] = True
        await query.edit_message_text("Kirim USER ID berupa angka untuk mencari pengguna.", reply_markup=_back())
        return
    if action == "user_stats":
        stats = db.user_counts()
        table = build_table(["METRIK", "JUMLAH"], [
            ("Total pengguna", stats["total"] or 0),
            ("Aktif 30 hari", stats["active"] or 0),
            ("Banned", stats["banned"] or 0),
        ])
        await query.edit_message_text("<b>USER STATISTICS</b>\\n" + table,
                                      reply_markup=_back(), parse_mode="HTML")
        return
    if action.startswith("user_view:"):
        uid = int(action.split(":", 1)[1])
        user = db.get_user(uid)
        if not user:
            await query.edit_message_text("Pengguna tidak ditemukan.", reply_markup=_back())
            return
        verb = "unban" if user["is_banned"] else "ban"
        label = "UNBLOCK USER" if verb == "unban" else "BLOCK USER"
        table = build_table(["INFORMASI", "DETAIL"], [
            ("User ID", uid), ("Username", "@" + (user.get("username") or "-")),
            ("Nama", user.get("first_name") or "-"),
            ("Status", "BANNED" if user["is_banned"] else "ACTIVE"),
        ])
        await query.edit_message_text("<b>USER PROFILE</b>\\n" + table,
            reply_markup=_kb([[(label, f"user_confirm:{verb}:{uid}")],
                              [("BACK", "user_list")]]), parse_mode="HTML")
        return
    if action.startswith("user_confirm:"):
        _, verb, raw_uid = action.split(":", 2)
        uid = int(raw_uid)
        await query.edit_message_text(
            f"Konfirmasi {'blokir' if verb == 'ban' else 'buka blokir'} pengguna {uid}?",
            reply_markup=_kb([[("✅ CONFIRM", f"user_apply:{verb}:{uid}")],
                              [("❌ CANCEL", f"user_view:{uid}")]]))
        return
    if action.startswith("user_apply:"):
        _, verb, raw_uid = action.split(":", 2)
        uid = int(raw_uid)
        import bot
        if verb not in {"ban", "unban"} or (verb == "ban" and uid in bot.ADMIN_IDS):
            await query.edit_message_text("Aksi pengguna tidak valid atau tidak diizinkan.", reply_markup=_back())
            return
        if not db.set_user_banned(uid, verb == "ban"):
            await query.edit_message_text("Pengguna tidak ditemukan; tidak ada perubahan.", reply_markup=_back())
            return
        await query.edit_message_text(
            f"✅ Status pengguna {uid} berhasil diperbarui.",
            reply_markup=_kb([[("VIEW USER", f"user_view:{uid}")],
                              [("BACK TO USERS", "user_list")]]))
        return
    if action == "files":
        with db.connection() as conn:
            rows = conn.execute("SELECT code,file_type,file_name,file_size FROM shared_files ORDER BY created_at DESC LIMIT 20").fetchall()
        body = "\n".join(f"{r['code']} | {html.escape(r['file_name'] or r['file_type'])} | {r['file_size'] or 0} bytes" for r in rows) or "Belum ada file."
        await query.edit_message_text("<b>FILE MANAGEMENT</b>\n"+body+"\n\nKelola dengan /linkinfo, /revoke dan /restore. Lihat /filestats, /topfiles, /storageinfo, /ownerfiles dan /deliveries.", reply_markup=_back(), parse_mode="HTML")
        return
    if action == "payment_list":
        from payment import store
        rows = store.list_recent_payments(15)
        table = build_table(["TRANSAKSI", "STATUS", "NOMINAL"], [
            (r["trx_id"], r["status"], f"Rp{int(r['amount']):,}") for r in rows
        ])
        await query.edit_message_text("<b>PAYMENT HISTORY (READ ONLY)</b>\n"+table+"\nStatus PAID hanya boleh berasal dari verifikasi gateway/webhook.", reply_markup=_back(), parse_mode="HTML")
        return
    if action == "backup":
        info = db.database_stats()
        await query.edit_message_text(f"<b>DATABASE</b>\nIntegrity: {html.escape(info['integrity'])}\nTables: {len(info['tables'])}\nPath: <code>{html.escape(info['path'])}</code>\n\nBackup file tersedia melalui /backup.", reply_markup=_back(), parse_mode="HTML")
        return
    if action == "config_settings":
        m = db.get_setting("maintenance", "OFF")
        p = db.get_setting("protect_content", "OFF")
        await query.edit_message_text(f"<b>BOT CONFIGURATION</b>\nMaintenance: {m}\nContent protection: {p}", reply_markup=_kb([[("TOGGLE MAINTENANCE", "toggle:maintenance"),("TOGGLE PROTECTION","toggle:protect_content")],[("BACK","home")]]), parse_mode="HTML")
        return
    if action.startswith("toggle:"):
        key = action.split(":",1)[1]
        if key not in {"maintenance", "protect_content"}:
            await query.answer("Pengaturan tidak valid.", show_alert=True); return
        old = db.get_setting(key, "OFF")
        new = "OFF" if old == "ON" else "ON"
        db.set_setting(key, new)
        log.info("admin=%s setting_changed key=%s value=%s", query.from_user.id, key, new)
        await query.edit_message_text(f"Pengaturan {key} sekarang {new}.", reply_markup=_back())
        return
    if action == "channels":
        channels = db.list_required_channels()
        body = "\n".join(f"{html.escape(c['title'])} — <code>{html.escape(c['chat_id'])}</code>" for c in channels) or "Belum ada required channel."
        await query.edit_message_text("<b>CHANNEL SETTINGS</b>\n"+body+"\n\nValidasi channel dan pengelolaan lanjutan tersedia melalui /testchannels, /addchannel, /delchannel.", reply_markup=_back(), parse_mode="HTML")
        return
    if action == "logs":
        with db.connection() as conn:
            rows = conn.execute("SELECT user_id,file_code,batch_id,success,state,created_at FROM delivery_events ORDER BY id DESC LIMIT 15").fetchall()
        body = "\n".join(f"{r['created_at']} | user {r['user_id']} | {r['state'] or ('OK' if r['success'] else 'FAIL')} | {html.escape(r['file_code'] or r['batch_id'] or '-')}" for r in rows) or "Belum ada delivery log."
        await query.edit_message_text("<b>RECENT DELIVERY LOGS</b>\n"+body, reply_markup=_back(), parse_mode="HTML")
        return
    if action == "broadcast_create":
        context.user_data["xap_broadcast_input"] = True
        await query.edit_message_text(
            "Kirim isi broadcast teks. Bot akan membuat preview dan meminta konfirmasi sebelum pengiriman.",
            reply_markup=_back())
        return
    if action == "order_list":
        import sin_district
        rows = sin_district.list_recent_orders(20)
        if not rows:
            await query.edit_message_text("Belum ada order.", reply_markup=_back())
            return
        buttons = []
        table = build_table(["ORDER ID", "STATUS", "TOTAL"], [
            (str(order.get("order_ref") or order.get("order_id") or ""),
             str(order.get("status") or "-"), f"Rp{int(order.get('total') or 0):,}")
            for order in rows
        ])
        for order in rows:
            ref = str(order.get("order_ref") or order.get("order_id") or "")
            if ref:
                buttons.append([(f"VIEW {ref[:24]}", f"order_view:{ref}")])
        buttons.append([("BACK", "orders")])
        await query.edit_message_text("<b>RECENT ORDERS — READ ONLY</b>\n"+table,
                                      reply_markup=_kb(buttons), parse_mode="HTML")
        return
    if action.startswith("order_view:"):
        import sin_district
        ref = action.split(":", 1)[1]
        order = sin_district.get_order(ref)
        if not order:
            await query.edit_message_text("Order tidak ditemukan.", reply_markup=_back())
            return
        await query.edit_message_text(
            "<b>ORDER DETAIL — READ ONLY</b>\n\n" + html.escape(str(sin_district.format_order(order))),
            reply_markup=_kb([[("BACK TO ORDERS", "order_list")]]), parse_mode="HTML")
        return
    if action == "broadcast_history":
        with db.connection() as conn:
            rows = conn.execute(
                "SELECT id,started_at,total,success,failed,status FROM broadcast_runs ORDER BY id DESC LIMIT 10"
            ).fetchall()
        table = build_table(["ID", "STATUS", "TARGET", "OK", "GAGAL", "WAKTU"], [
            (r["id"], r["status"], r["total"], r["success"], r["failed"], r["started_at"])
            for r in rows
        ])
        await query.edit_message_text("<b>BROADCAST HISTORY</b>\n" + table if rows else
                                      "<b>BROADCAST HISTORY</b>\nBelum ada riwayat broadcast.",
                                      reply_markup=_back(), parse_mode="HTML")
        return
    if action == "testimonial":
        await query.edit_message_text("Testimonial: modul payment/testimonials.py mengelola pengiriman. Pengaturan channel/log dapat diperiksa melalui konfigurasi environment dan database settings. Tidak ada tindakan manual untuk memalsukan status pembayaran.", reply_markup=_back())
        return
    if action == "security":
        import bot
        await query.edit_message_text("<b>SECURITY</b>\nAdmin IDs berasal dari environment ADMIN_IDS:\n"+", ".join(str(x) for x in sorted(bot.ADMIN_IDS))+"\n\nRole granularity dan perubahan admin persisten belum tersedia; tidak ada tombol yang mengubah akses secara tidak aman.", reply_markup=_back(), parse_mode="HTML")
        return
    if action == "help":
        await query.edit_message_text("Pusat bantuan admin tersedia melalui modul admin_help_center.py. Gunakan /adminhelp.", reply_markup=_back())
        return
    section = SECTIONS.get(action)
    if section:
        await query.edit_message_text("<b>"+html.escape(section[0])+"</b>\n\n"+ "\n".join("• "+html.escape(x) for x in section[1]), reply_markup=_back(), parse_mode="HTML")
        return
    await query.edit_message_text("Aksi tidak dikenal.", reply_markup=_back())

async def panel_callback(update, context):
    if await _deny(update, query=True): return
    q = update.callback_query
    if not q.message or q.message.chat_id != q.from_user.id:
        await q.answer("Panel hanya berlaku di chat pribadi admin.", show_alert=True); return
    await q.answer()
    action = q.data[len(PREFIX):]
    try:
        await _render(q, context, action)
    except Exception:
        log.exception("Admin panel action failed: admin=%s action=%s", q.from_user.id, action)
        await q.edit_message_text("Operasi gagal. Data tidak diubah jika transaksi database gagal. Periksa log server.", reply_markup=_back())

async def panel_input_handler(update, context):
    if not _authorized(update) or not _private(update):
        return
    message = update.effective_message
    raw = (message.text or "").strip()
    if context.user_data.pop("xap_user_search", False):
        if not raw.isdigit() or int(raw) <= 0:
            context.user_data["xap_user_search"] = True
            await message.reply_text("USER ID tidak valid. Kirim angka positif.")
            return
        user = db.get_user(int(raw))
        if not user:
            await message.reply_text("Pengguna tidak ditemukan.", reply_markup=_back())
            return
        await message.reply_text(
            f"USER PROFILE\nID: {user['user_id']}\n"
            f"Username: @{user.get('username') or '-'}\n"
            f"Status: {'BANNED' if user['is_banned'] else 'ACTIVE'}",
            reply_markup=_kb([[("VIEW / MANAGE USER", f"user_view:{user['user_id']}")],
                              [("CANCEL", "users")]]))
        return
    if context.user_data.pop("xap_broadcast_input", False):
        if not raw or len(raw) > 4096:
            context.user_data["xap_broadcast_input"] = True
            await message.reply_text("Pesan kosong atau terlalu panjang. Kirim teks maksimal 4096 karakter.")
            return
        context.args = [raw]
        import sin_admin
        await sin_admin.broadcast(update, context)


def register(application):
    application.add_handler(CommandHandler("admin", open_panel))
    application.add_handler(CallbackQueryHandler(panel_callback, pattern=r"^xap:"))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, panel_input_handler),
        group=2,
    )
