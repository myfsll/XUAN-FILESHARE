"""Admin-only product catalogue management for SIN DISTRICT.

Uses district_products as the source of truth. Products are archived by setting
active=0; order-item snapshots and product IDs are never deleted or rewritten.
"""
from contextlib import nullcontext
import html
import json
import logging
import secrets
import time

from telegram import InlineKeyboardMarkup
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.constants import ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, filters

import sin_district as district
import sin_fileshare_db as db
from telegram_tables import build_table

logger = logging.getLogger("sin-product-admin")
PREFIX = "product_admin:"
SESSION_KEY = "product_admin_session"
PENDING_KEY = "product_admin_pending_change"
PAGE_SIZE = 8


def init_db():
    with db.connection() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS district_product_audit (
            audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            product_id INTEGER NOT NULL,
            before_json TEXT,
            after_json TEXT,
            success INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE INDEX IF NOT EXISTS idx_product_audit_product
                        ON district_product_audit(product_id, audit_id DESC)""")


def _admin(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)


def _deny(update):
    return not _admin(update)


def _private_update(update):
    chat = getattr(update, "effective_chat", None)
    if chat is None:
        chat = getattr(getattr(update, "effective_message", None), "chat", None)
    return bool(chat and getattr(chat, "type", None) == "private")


async def _guard_admin_private(update):
    """Fail closed unless the caller is an authorized admin in a private chat."""
    if not _admin(update):
        message = getattr(update, "effective_message", None)
        if message:
            await message.reply_text("⛔ Pengelolaan produk hanya tersedia untuk admin.")
        logger.warning("Product-management command denied for user %s", getattr(getattr(update, "effective_user", None), "id", None))
        return False
    if not _private_update(update):
        message = getattr(update, "effective_message", None)
        if message:
            await message.reply_text("Demi keamanan, pengelolaan produk hanya dapat digunakan melalui chat pribadi bot.")
        return False
    logger.info("Product-management admin %s authorized", update.effective_user.id)
    return True


def _private_owner(query):
    return bool(query.message and query.message.chat_id == query.from_user.id)


def _button(label, action, style=None):
    # Keep the optional argument for existing call sites, but do not send the
    # Bot API style field: some Telegram API deployments reject button styles.
    return InlineKeyboardButton(text=label, callback_data=PREFIX + action)


def _single(buttons):
    from keyboard_layout import build_single_column_keyboard
    return build_single_column_keyboard(buttons)


def _session(context, product_id=None, action=None):
    token = secrets.token_urlsafe(6)
    context.user_data[SESSION_KEY] = {
        "token": token,
        "product_id": int(product_id) if product_id is not None else None,
        "action": action,
        "created_at": time.time(),
    }
    return token


def _valid_session(context, token, product_id=None, action=None):
    session = context.user_data.get(SESSION_KEY) or {}
    if not token or not secrets.compare_digest(str(session.get("token", "")), str(token)):
        return None
    created_at = session.get("created_at")
    if not isinstance(created_at, (int, float)) or time.time() - created_at > 900:
        context.user_data.pop(SESSION_KEY, None)
        context.user_data.pop(PENDING_KEY, None)
        context.user_data.pop("product_admin_change_preview", None)
        return None
    if product_id is not None:
        try:
            if int(session.get("product_id") or 0) != int(product_id):
                return None
        except (TypeError, ValueError):
            return None
    if action is not None:
        allowed = action if isinstance(action, (tuple, list, set)) else (action,)
        if session.get("action") not in allowed:
            return None
    return session


def _audit(admin_id, action, product_id, before=None, after=None, success=True, *, conn=None):
    with (db.connection() if conn is None else nullcontext(conn)) as conn:
        conn.execute(
            """INSERT INTO district_product_audit(
                   admin_id,action,product_id,before_json,after_json,success
               ) VALUES(?,?,?,?,?,?)""",
            (
                int(admin_id), str(action), int(product_id),
                json.dumps(before, ensure_ascii=False, sort_keys=True) if before is not None else None,
                json.dumps(after, ensure_ascii=False, sort_keys=True) if after is not None else None,
                int(bool(success)),
            ),
        )


def audit_product_banner(admin_id, product_id, had_previous=False):
    """Record a successfully stored product banner without persisting Telegram file IDs."""
    _audit(admin_id, "change_banner", product_id,
           before={"banner": "available" if had_previous else "missing"},
           after={"banner": "available"})


def audit_product_banner_failure(admin_id, product_id, error):
    try:
        _audit(admin_id, "change_banner", product_id,
               after={"error": str(error)[:300]}, success=False)
    except Exception:
        logger.exception("Could not record failed product-banner audit")


def _product(product_id):
    return district.get_product(int(product_id))


def _detail_text(product):
    import sin_banners
    banner = "Available" if sin_banners.get_banner("product", product["product_id"]) else "Not Available"
    description = (product.get("description") or "").strip()
    table = build_table(["INFORMASI", "DETAIL"], [
        ("Product ID", product["product_id"]), ("Product Name", product["name"]),
        ("Price", f"Rp{int(product['price']):,}"),
        ("Status", "ACTIVE" if product["active"] else "INACTIVE"),
        ("Banner", banner), ("Description", description or "-"),
        ("Stock", "Unlimited" if product["stock"] == -1 else product["stock"]),
        ("Kategori", product.get("category_id") or "—"),
        ("Urutan", product.get("position",0)),
        ("Tampil", "Ya" if product.get("visible",1) else "Tidak"),
    ])
    return "<b>PRODUCT DETAIL</b>\n" + table


def _detail_keyboard(product_id, token, page=0):
    from keyboard_layout import build_adaptive_keyboard
    actions = [
        _button("CHANGE PRODUCT", f"fields:{product_id}:{token}", "primary"),
        _button("DELETE PRODUCT", f"delete:{product_id}:{token}", "danger"),
        _button("BACK TO PRODUCT LIST", f"list:{page}:{token}", "secondary"),
    ]
    return build_adaptive_keyboard(actions)


def _change_keyboard(product, token):
    from keyboard_layout import build_two_column_keyboard, build_single_column_keyboard
    fields = [
        _button("CHANGE NAME", f"field:name:{product['product_id']}:{token}", "primary"),
        _button("CHANGE PRICE", f"field:price:{product['product_id']}:{token}", "primary"),
        _button("CHANGE DESCRIPTION", f"field:description:{product['product_id']}:{token}", "primary"),
        _button("CHANGE BANNER", f"field:banner:{product['product_id']}:{token}", "primary"),
        _button("CHANGE STATUS", f"field:status:{product['product_id']}:{token}", "primary"),
    ]
    rows = list(build_two_column_keyboard(fields).inline_keyboard)
    rows.extend(build_single_column_keyboard([
        _button("BACK", f"view:{product['product_id']}:{token}:0", "secondary"),
    ]).inline_keyboard)
    return InlineKeyboardMarkup(rows)


def _product_page(page):
    page = max(0, int(page))
    offset = page * PAGE_SIZE
    with db.connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM district_products").fetchone()[0]
        rows = conn.execute(
            """SELECT product_id,name,price,active FROM district_products
               ORDER BY product_id LIMIT ? OFFSET ?""",
            (PAGE_SIZE, offset),
        ).fetchall()
    return [dict(row) for row in rows], int(total)


async def _show_list(message, context, page=0, edit=False):
    from keyboard_layout import build_single_column_keyboard
    rows, total = _product_page(page)
    table = build_table(["ID", "PRODUCT", "PRICE", "STATUS"], [
        (row["product_id"], row["name"], f"Rp{int(row['price']):,}",
         "ACTIVE" if row["active"] else "INACTIVE") for row in rows
    ])
    token = _session(context, action="list")
    buttons = [
        _button(f"#{row['product_id']} — {row['name'][:24]}", f"view:{row['product_id']}:{token}:{page}")
        for row in rows
    ]
    navigation = []
    if page > 0:
        navigation.append(_button("PREVIOUS", f"list:{page - 1}:{token}", "secondary"))
    if (page + 1) * PAGE_SIZE < total:
        navigation.append(_button("NEXT", f"list:{page + 1}:{token}", "secondary"))
    if navigation:
        buttons.extend(navigation)
    markup = build_single_column_keyboard(buttons)
    text = "<b>PRODUCT DATABASE</b>\n" + table + f"\nHalaman {page + 1} • Total {total}"
    if edit:
        await message.edit_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
    else:
        await message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


def _parse_id(context):
    if len(context.args) != 1 or not context.args[0].isdigit():
        return None
    value = int(context.args[0])
    return value if value > 0 else None


async def productid_command(update, context):
    if not await _guard_admin_private(update):
        return
    if not context.args:
        await _show_list(update.effective_message, context)
        return
    product_id = _parse_id(context)
    if product_id is None:
        await update.effective_message.reply_text("Format: /productid [PRODUCT_ID]. ID harus berupa angka positif.")
        return
    product = _product(product_id)
    if not product:
        await update.effective_message.reply_text("PRODUCT_ID tidak ditemukan.")
        return
    token = _session(context, product_id, "detail")
    await update.effective_message.reply_text(
        _detail_text(product), reply_markup=_detail_keyboard(product_id, token),
        parse_mode=ParseMode.HTML,
    )


async def products_alias(update, context):
    if not await _guard_admin_private(update):
        return
    await _show_list(update.effective_message, context)


async def deleteproduct_command(update, context):
    if not await _guard_admin_private(update):
        return
    product_id = _parse_id(context)
    if product_id is None:
        await update.effective_message.reply_text("Format: /deleteproduct <PRODUCT_ID>")
        return
    product = _product(product_id)
    if not product:
        await update.effective_message.reply_text("PRODUCT_ID tidak ditemukan.")
        return
    token = _session(context, product_id, "delete")
    markup = _single([
        _button("CONFIRM DELETE", f"confirm_delete:{product_id}:{token}", "danger"),
        _button("CANCEL", f"cancel:{token}", "secondary"),
    ])
    await update.effective_message.reply_text(
        "<b>DELETE PRODUCT — SOFT DELETE</b>\n\n" + _detail_text(product)
        + "\n\nProduk akan diarsipkan (INACTIVE). Riwayat order lama tetap dipertahankan.\nYakin melanjutkan?",
        reply_markup=markup, parse_mode=ParseMode.HTML,
    )


async def changeproduct_command(update, context):
    if not await _guard_admin_private(update):
        return
    product_id = _parse_id(context)
    if product_id is None:
        await update.effective_message.reply_text("Format: /changeproduct <PRODUCT_ID>")
        return
    product = _product(product_id)
    if not product:
        await update.effective_message.reply_text("PRODUCT_ID tidak ditemukan.")
        return
    token = _session(context, product_id, "change")
    await update.effective_message.reply_text(
        "<b>CHANGE PRODUCT</b>\n\n" + _detail_text(product)
        + "\n\nPilih informasi yang ingin diubah:",
        reply_markup=_change_keyboard(product, token), parse_mode=ParseMode.HTML,
    )


def _prepare_change(context, product_id, field, value):
    product = _product(product_id)
    if not product:
        raise ValueError("Produk tidak ditemukan.")
    before = dict(product)
    after = dict(product)
    if field == "name":
        value = str(value).strip()
        if not value or len(value) > 100:
            raise ValueError("Nama harus berisi 1–100 karakter.")
        after["name"] = value
    elif field == "price":
        raw = str(value).strip()
        if not raw.isdigit() or int(raw) <= 0:
            raise ValueError("Harga harus berupa angka bulat positif.")
        after["price"] = int(raw)
    elif field == "description":
        value = str(value).strip()
        if len(value) > 1000:
            raise ValueError("Deskripsi maksimal 1.000 karakter.")
        after["description"] = value
    elif field == "status":
        after["active"] = int(value)
    else:
        raise ValueError("Field perubahan tidak dikenal.")
    return before, after


def update_product_fields(product_id, changes, admin_id=0):
    """Atomically update existing product columns and write an audit snapshot."""
    allowed = {"name", "price", "description", "active"}
    if not changes or not set(changes).issubset(allowed):
        raise ValueError("Field produk tidak valid.")
    pid = int(product_id)
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM district_products WHERE product_id=?", (pid,)).fetchone()
        if not row:
            raise ValueError("Produk tidak ditemukan.")
        before = dict(row)
        after = dict(before)
        if "name" in changes:
            name = str(changes["name"]).strip()
            if not name or len(name) > 100:
                raise ValueError("Nama harus berisi 1–100 karakter.")
            duplicate = conn.execute(
                "SELECT product_id FROM district_products WHERE lower(name)=lower(?) AND product_id<>?",
                (name, pid),
            ).fetchone()
            if duplicate:
                raise ValueError("Nama produk sudah digunakan produk lain.")
            after["name"] = name
        if "price" in changes:
            price = int(changes["price"])
            if price <= 0:
                raise ValueError("Harga harus lebih besar dari nol.")
            after["price"] = price
        if "description" in changes:
            description = str(changes["description"]).strip()
            if len(description) > 1000:
                raise ValueError("Deskripsi maksimal 1.000 karakter.")
            after["description"] = description
        if "active" in changes:
            after["active"] = 1 if bool(changes["active"]) else 0
        assignments = ", ".join(f"{key}=?" for key in changes)
        values = [after[key] for key in changes]
        conn.execute(
            f"UPDATE district_products SET {assignments},updated_at=CURRENT_TIMESTAMP WHERE product_id=?",
            (*values, pid),
        )
        conn.execute(
            """INSERT INTO district_product_audit(
                   admin_id,action,product_id,before_json,after_json,success
               ) VALUES(?,?,?,?,?,1)""",
            (
                int(admin_id), "update:" + ",".join(sorted(changes)), pid,
                json.dumps(before, ensure_ascii=False, sort_keys=True),
                json.dumps(after, ensure_ascii=False, sort_keys=True),
            ),
        )
    return before, after


def deactivate_product(product_id, admin_id):
    """Soft-delete a product without touching historical order snapshots."""
    pid = int(product_id)
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM district_products WHERE product_id=?", (pid,)).fetchone()
        if not row:
            raise ValueError("Produk tidak ditemukan.")
        before = dict(row)
        if not before["active"]:
            raise ValueError("Produk sudah berstatus INACTIVE.")
        conn.execute(
            "UPDATE district_products SET active=0,updated_at=CURRENT_TIMESTAMP WHERE product_id=? AND active=1",
            (pid,),
        )
        after = dict(before)
        after["active"] = 0
        conn.execute(
            """INSERT INTO district_product_audit(
                   admin_id,action,product_id,before_json,after_json,success
               ) VALUES(?,?,?,?,?,1)""",
            (
                int(admin_id), "soft_delete", pid,
                json.dumps(before, ensure_ascii=False, sort_keys=True),
                json.dumps(after, ensure_ascii=False, sort_keys=True),
            ),
        )
    return before, after


async def receive_product_field(update, context):
    pending = context.user_data.get(PENDING_KEY)
    if not pending:
        return
    if _deny(update):
        context.user_data.pop(PENDING_KEY, None)
        return
    if not _private_update(update):
        return
    if not _valid_session(
        context, pending.get("token"), pending.get("product_id"), "change"
    ):
        context.user_data.pop(PENDING_KEY, None)
        await update.effective_message.reply_text(
            "Sesi perubahan produk sudah kedaluwarsa. Jalankan /changeproduct kembali."
        )
        return
    message = update.effective_message
    value = (message.text or "").strip()
    field = pending["field"]
    if field == "description" and value == "-":
        value = ""
    product_id = int(pending["product_id"])
    token = pending["token"]
    if field == "name" and (not value or len(value) > 100):
        await message.reply_text("Nama harus berisi 1–100 karakter. Kirim ulang.")
        return
    if field == "price" and (not value.isdigit() or int(value) <= 0):
        await message.reply_text("Harga harus berupa angka bulat positif. Kirim ulang.")
        return
    if field == "description" and len(value) > 1000:
        await message.reply_text("Deskripsi maksimal 1.000 karakter. Kirim ulang.")
        return
    try:
        before, after = _prepare_change(context, product_id, field, value)
    except ValueError as exc:
        await message.reply_text(str(exc))
        return
    context.user_data.pop(PENDING_KEY, None)
    context.user_data["product_admin_change_preview"] = {
        "token": token, "product_id": product_id, "field": field,
        "value": after[field],
    }
    old = before[field]
    new = after[field]
    if field == "price":
        old, new = f"Rp{int(old):,}", f"Rp{int(new):,}"
    elif field == "active":
        old, new = ("ACTIVE" if old else "INACTIVE"), ("ACTIVE" if new else "INACTIVE")
    markup = _single([
        _button("CONFIRM CHANGE", f"apply:{token}", "success"),
        _button("CANCEL", f"cancel:{token}", "secondary"),
    ])
    await message.reply_text(
        "<b>CONFIRM PRODUCT CHANGE</b>\n\n"
        f"Product ID: <code>{product_id}</code>\n"
        f"Field: <b>{field.upper()}</b>\n"
        f"Old: <code>{html.escape(str(old))}</code>\n"
        f"New: <code>{html.escape(str(new))}</code>\n\nSimpan perubahan?",
        reply_markup=markup, parse_mode=ParseMode.HTML,
    )


async def product_callback(update, context):
    query = update.callback_query
    if not query or not query.data or not query.data.startswith(PREFIX):
        return
    if _deny(update):
        await query.answer("Khusus admin.", show_alert=True)
        return
    if not _private_owner(query):
        await query.answer("Aksi ini hanya berlaku di chat pribadi admin.", show_alert=True)
        return
    if context.user_data.get("set_txt_pending"):
        await query.answer("Batalkan sesi SET TXT terlebih dahulu.", show_alert=True)
        return
    payload = query.data[len(PREFIX):].split(":")
    action = payload[0]
    await query.answer()

    if action == "cancel":
        token = payload[1] if len(payload) > 1 else ""
        if not _valid_session(context, token):
            await query.edit_message_text("Sesi sudah kedaluwarsa.")
            return
        context.user_data.pop(SESSION_KEY, None)
        context.user_data.pop(PENDING_KEY, None)
        context.user_data.pop("product_admin_change_preview", None)
        await query.edit_message_text("Aksi pengelolaan produk dibatalkan.")
        return

    if action == "list":
        if len(payload) != 3 or not _valid_session(context, payload[2], action=("list", "detail")):
            await query.edit_message_text("Sesi daftar produk tidak valid atau kedaluwarsa.")
            return
        try:
            page = int(payload[1])
            if page < 0 or page > 100000:
                raise ValueError
        except ValueError:
            await query.edit_message_text("Nomor halaman tidak valid.")
            return
        await _show_list(query.message, context, page, edit=True)
        return

    if action == "view":
        if len(payload) != 4 or not _valid_session(context, payload[2], action=("list", "change")):
            await query.edit_message_text("Sesi detail produk tidak valid atau kedaluwarsa.")
            return
        try:
            pid, page = int(payload[1]), int(payload[3])
            if pid <= 0 or page < 0 or page > 100000:
                raise ValueError
        except ValueError:
            await query.edit_message_text("PRODUCT_ID atau halaman tidak valid.")
            return
        product = _product(pid)
        if not product:
            await query.edit_message_text("Produk tidak ditemukan.")
            return
        token = _session(context, pid, "detail")
        await query.edit_message_text(
            _detail_text(product), reply_markup=_detail_keyboard(pid, token, page),
            parse_mode=ParseMode.HTML,
        )
        return

    if action == "fields":
        if len(payload) != 3 or not _valid_session(context, payload[2], payload[1], "detail"):
            await query.edit_message_text("Sesi perubahan produk tidak valid atau kedaluwarsa.")
            return
        product = _product(int(payload[1]))
        if not product:
            await query.edit_message_text("Produk tidak ditemukan.")
            return
        token = _session(context, product["product_id"], "change")
        await query.edit_message_text(
            "<b>CHANGE PRODUCT</b>\n\n" + _detail_text(product)
            + "\n\nPilih informasi yang ingin diubah:",
            reply_markup=_change_keyboard(product, token), parse_mode=ParseMode.HTML,
        )
        return

    if action == "field":
        if len(payload) != 4 or not _valid_session(context, payload[3], payload[2], "change"):
            await query.edit_message_text("Sesi perubahan produk tidak valid atau kedaluwarsa.")
            return
        field, pid, token = payload[1], int(payload[2]), payload[3]
        product = _product(pid)
        if not product:
            await query.edit_message_text("Produk tidak ditemukan.")
            return
        if field == "banner":
            context.user_data["sin_pending_banner"] = {
                "banner_type": "product", "product_id": pid,
            }
            await query.edit_message_text(
                f"Kirim satu foto Telegram untuk banner produk #{pid} — {html.escape(product['name'])}.\n"
                "Banner lama tetap digunakan jika penyimpanan foto baru gagal."
            )
            return
        if field == "status":
            next_status = 0 if product["active"] else 1
            context.user_data["product_admin_change_preview"] = {
                "token": token, "product_id": pid, "field": "active",
                "value": next_status,
            }
            old = "ACTIVE" if product["active"] else "INACTIVE"
            new = "ACTIVE" if next_status else "INACTIVE"
            markup = _single([
                _button("CONFIRM CHANGE", f"apply:{token}", "success"),
                _button("CANCEL", f"cancel:{token}", "secondary"),
            ])
            await query.edit_message_text(
                f"<b>CONFIRM STATUS CHANGE</b>\n\nProduct ID: <code>{pid}</code>\nOld: <b>{old}</b>\nNew: <b>{new}</b>\n\nSimpan perubahan?",
                reply_markup=markup, parse_mode=ParseMode.HTML,
            )
            return
        if field not in {"name", "price", "description"}:
            await query.edit_message_text("Field perubahan tidak valid.")
            return
        context.user_data[PENDING_KEY] = {
            "token": token, "product_id": pid, "field": field,
        }
        prompts = {
            "name": "Kirim nama baru (1–100 karakter).",
            "price": "Kirim harga baru berupa angka bulat positif, tanpa titik atau koma.",
            "description": "Kirim deskripsi baru (maksimal 1.000 karakter). Kirim '-' untuk mengosongkan deskripsi.",
        }
        await query.edit_message_text(f"<b>{field.upper()}</b>\n\n{prompts[field]}")
        if field == "description":
            context.user_data[PENDING_KEY]["allow_clear"] = True
        return

    if action == "delete":
        if len(payload) != 3 or not _valid_session(context, payload[2], payload[1], "detail"):
            await query.edit_message_text("Sesi penghapusan tidak valid atau kedaluwarsa.")
            return
        pid = int(payload[1])
        product = _product(pid)
        if not product:
            await query.edit_message_text("Produk tidak ditemukan.")
            return
        delete_token = _session(context, pid, "delete")
        markup = _single([
            _button("CONFIRM DELETE", f"confirm_delete:{pid}:{delete_token}", "danger"),
            _button("CANCEL", f"cancel:{delete_token}", "secondary"),
        ])
        await query.edit_message_text(
            "<b>DELETE PRODUCT — SOFT DELETE</b>\n\n" + _detail_text(product)
            + "\n\nProduk akan diarsipkan sebagai INACTIVE. Riwayat order tetap aman.\nYakin melanjutkan?",
            reply_markup=markup, parse_mode=ParseMode.HTML,
        )
        return

    if action == "confirm_delete":
        if len(payload) != 3 or not _valid_session(context, payload[2], payload[1], "delete"):
            await query.edit_message_text("Sesi konfirmasi tidak valid, kedaluwarsa, atau sudah digunakan.")
            return
        pid = int(payload[1])
        try:
            before, after = deactivate_product(pid, query.from_user.id)
        except ValueError as exc:
            try:
                _audit(query.from_user.id, "soft_delete_failed", pid,
                       before=_product(pid), after={"error": str(exc)}, success=False)
            except Exception:
                logger.exception("Could not record failed product deletion")
            await query.edit_message_text(str(exc))
            return
        except Exception:
            logger.exception("Database failure while soft-deleting product %s", pid)
            await query.edit_message_text(
                "Gagal mengarsipkan produk karena kesalahan database. Data sebelumnya dipertahankan; periksa log server."
            )
            return
        context.user_data.pop(SESSION_KEY, None)
        context.user_data.pop(PENDING_KEY, None)
        await query.edit_message_text(
            f"Produk #{pid} berhasil diarsipkan (INACTIVE).\nRiwayat order lama tidak diubah."
        )
        logger.info("Admin %s soft-deleted product %s", query.from_user.id, pid)
        return

    if action == "apply":
        token = payload[1] if len(payload) == 2 else ""
        preview = context.user_data.get("product_admin_change_preview") or {}
        if (not preview or not secrets.compare_digest(str(preview.get("token", "")), token)
                or not _valid_session(context, token, preview.get("product_id"), "change")):
            await query.edit_message_text("Konfirmasi perubahan tidak valid, kedaluwarsa, atau sudah digunakan.")
            return
        pid = int(preview["product_id"])
        field = preview["field"]
        value = preview["value"]
        try:
            before, after = update_product_fields(pid, {field: value}, query.from_user.id)
        except ValueError as exc:
            try:
                _audit(query.from_user.id, "update_failed:" + field, pid,
                       before=_product(pid), after={"error": str(exc)}, success=False)
            except Exception:
                logger.exception("Could not record failed product update")
            await query.edit_message_text(str(exc))
            return
        except Exception:
            logger.exception("Database failure while updating product %s field %s", pid, field)
            await query.edit_message_text(
                "Gagal menyimpan perubahan karena kesalahan database. Data sebelumnya dipertahankan; periksa log server."
            )
            return
        context.user_data.pop("product_admin_change_preview", None)
        context.user_data.pop(SESSION_KEY, None)
        await query.edit_message_text(
            f"Perubahan produk #{pid} berhasil disimpan.\n"
            f"{field}: {html.escape(str(before[field]))} → {html.escape(str(after[field]))}"
        )
        logger.info("Admin %s updated product %s field %s", query.from_user.id, pid, field)
        return

    await query.edit_message_text("Aksi pengelolaan produk tidak dikenal.")


def register(application):
    init_db()
    import district_admin
    district_admin.register(application)
    # Keep the original /district_addproduct command and expose the shorter alias.
    application.add_handler(CommandHandler("addproduct", district.admin_addproduct))
    application.add_handler(CommandHandler("deleteproduct", deleteproduct_command))
    application.add_handler(CommandHandler("changeproduct", changeproduct_command))
    application.add_handler(CommandHandler("productid", productid_command))
    application.add_handler(CommandHandler("products", products_alias))
    application.add_handler(CallbackQueryHandler(product_callback, pattern=r"^product_admin:"))
    # Group 1 lets the existing welcome/report text handler run first; this
    # handler only consumes text when an admin field-edit session is pending.
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, receive_product_field),
        group=1,
    )
