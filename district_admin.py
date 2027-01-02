"""Private admin commands for SIN DISTRICT. Write operations need a fresh confirmation."""

import asyncio
import json
import re
import secrets
import sqlite3
import time
from datetime import datetime, timezone

from telegram.ext import CommandHandler, CallbackQueryHandler

import sin_district as shop
import sin_fileshare_db as db
import sin_banners as banners
import sin_product_admin as products
import set_txt
import district_store as store
from keyboard_layout import action, build_keyboard
from rich_text_engine import clone_rich_message, get_rich_message_payload, entities_json, message_to_html
from sin_ui import WIB, rupiah, timestamp, EXPIRED

GUIDE = {
    "addcategory": ("NAMA | DESKRIPSI | URUTAN", "Tambah kategori."),
    "categories": ("[HALAMAN]", "Daftar kategori dan status."),
    "editcategory": ("ID | NAMA | DESKRIPSI | URUTAN | AKTIF", "Ubah kategori."),
    "deletecategory": ("ID", "Nonaktifkan kategori tanpa menghapus produk."),
    "setcategory": ("PRODUK KATEGORI", "Gunakan 0 untuk melepas kategori."),
    "storemeta": (
        "ID | KATA KUNCI | DURASI | SYARAT | URUTAN | ULANG | TAMPIL",
        "Atur info produk. Flag 1 atau 0.",
    ),
    "storetext": ("category|detail ID", "Balas artikel atau teks berformat."),
    "storebanner": ("category|detail ID", "Balas foto banner."),
    "storefind": ("KATA [| HALAMAN]", "Cari produk termasuk yang nonaktif."),
    "productstats": ("ID", "Pesanan dan penjualan terverifikasi."),
    "shopsize": ("JUMLAH", "Atur 1–12 produk per halaman."),
    "district_voucher": (
        "KODE fixed|percent NILAI [MIN] [opsi]",
        "Opsi max, user, cap, start, end, pid, cat, first.",
    ),
    "editvoucher": ("KODE kunci=nilai ...", "Edit aturan. Gunakan active=1 untuk mengaktifkan."),
    "offvoucher": ("KODE", "Nonaktifkan voucher."),
    "voucherstats": ("KODE", "Lihat kuota dan pemakaian voucher."),
    "flashsale": (
        "PRODUK HARGA MULAI SELESAI KUOTA USER GABUNG",
        "Jadwal WIB YYYY-MM-DDTHH:MM. GABUNG 0 atau 1.",
    ),
    "editflash": ("ID HARGA MULAI SELESAI KUOTA USER GABUNG", "Ganti jadwal atau kuota promo."),
    "endflash": ("ID", "Hentikan promo."),
    "flashstats": ("[ID]", "Lihat promo terbaru atau statistik satu promo."),
}
READ = {"storefind", "categories", "productstats", "voucherstats", "flashstats"}
VOUCHER_KEYS = {
    "min": "min_total",
    "max": "max_uses",
    "user": "per_user",
    "cap": "ceiling",
    "pid": "product_id",
    "cat": "category_id",
    "start": "starts_at",
    "end": "expires_at",
    "first": "first_only",
    "active": "active",
    "value": "discount_value",
    "type": "discount_type",
}


def number(raw, minimum=0, maximum=100_000_000):
    if not re.fullmatch(r"-?[0-9]{1,16}", str(raw)) or not minimum <= int(raw) <= maximum:
        raise ValueError(f"Angka harus antara {minimum} dan {maximum}.")
    return int(raw)


def moment(text):
    try:
        dt = datetime.strptime(text, "%Y-%m-%dT%H:%M").replace(tzinfo=WIB)
    except ValueError:
        raise ValueError("Gunakan tanggal dan jam WIB, misalnya 2027-05-01T09:30.") from None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_voucher(cmd, args):
    code = args[0].upper()
    if not re.fullmatch(r"[\w-]{1,64}", code):
        raise ValueError("Kode voucher tidak valid.")
    if cmd == "district_voucher":
        updates = {"discount_type": args[1].lower(), "discount_value": number(args[2], 1)}
        opts = args[3:]
        if opts and "=" not in opts[0]:
            updates["min_total"] = number(opts.pop(0))
    elif cmd == "offvoucher":
        updates, opts = {"active": 0}, []
    else:
        if len(args) < 2:
            raise ValueError("Sertakan kunci=nilai.")
        updates, opts = {}, args[1:]
    for option in opts:
        key, sep, value = option.partition("=")
        if key not in VOUCHER_KEYS or not sep:
            raise ValueError("Opsi voucher tidak dikenal.")
        if key in ("start", "end"):
            val = None if value == "-" else moment(value)
        elif key == "type":
            val = value.lower()
        elif key in ("pid", "cat"):
            val = number(value) or None
        else:
            val = number(value, maximum=1 if key in ("first", "active") else 100_000_000)
        updates[VOUCHER_KEYS[key]] = val
    return dict(code=code, **updates)


def parse(cmd, args, reply=None):
    exact = {
        "shopsize": 1,
        "setcategory": 2,
        "district_stock": 2,
        "storetext": 2,
        "storebanner": 2,
        "offvoucher": 1,
        "endflash": 1,
        "deletecategory": 1,
    }
    if cmd in exact and len(args) != exact[cmd]:
        raise ValueError("Jumlah parameter tidak sesuai.")
    parts = [s.strip() for s in " ".join(args).split("|")]
    if cmd == "editcategory" and len(parts) != 5:
        raise ValueError("Gunakan lima kolom kategori.")
    if cmd in ("addcategory", "editcategory"):
        data = {}
        if cmd == "editcategory":
            data["id"] = number(parts.pop(0), 1)
            data["active"] = number(parts.pop(), 0, 1)
        if not 1 <= len(parts) <= 3 or not 1 <= len(parts[0]) <= 48:
            raise ValueError("Nama kategori harus 1–48 karakter.")
        desc = parts[1] if len(parts) > 1 else ""
        if len(desc) > 400:
            raise ValueError("Deskripsi maksimal 400 karakter.")
        return dict(
            data, name=parts[0], description=desc, position=number(parts[2]) if len(parts) > 2 else 0
        )
    if cmd == "storemeta":
        if len(parts) != 7 or any(len(v) > 250 for v in parts[1:4]):
            raise ValueError("Gunakan tujuh kolom. Teks tiap kolom maksimal 250 karakter.")
        return dict(
            product_id=number(parts[0], 1),
            keywords=parts[1],
            duration=parts[2],
            terms=parts[3],
            position=number(parts[4]),
            repeatable=number(parts[5], 0, 1),
            visible=number(parts[6], 0, 1),
        )
    if cmd == "setcategory":
        return dict(product_id=number(args[0], 1), category_id=number(args[1]) or None)
    if cmd in ("flashsale", "editflash"):
        if len(args) != 7:
            raise ValueError("Gunakan tujuh parameter promo.")
        return {
            ("product_id" if cmd == "flashsale" else "id"): number(args[0], 1),
            "price": number(args[1], 1),
            "starts_at": moment(args[2]),
            "ends_at": moment(args[3]),
            "quota": number(args[4]),
            "per_user": number(args[5]),
            "stack": number(args[6], 0, 1),
            "active": 1,
        }
    if cmd in ("district_voucher", "editvoucher", "offvoucher"):
        return parse_voucher(cmd, args)
    if cmd in ("deletecategory", "endflash"):
        return dict(id=number(args[0], 1), active=0)
    if cmd == "shopsize":
        return {"value": number(args[0], 1, 12)}
    if cmd == "district_stock":
        return dict(product_id=number(args[0], 1), stock=number(args[1], -1))
    if cmd in ("storetext", "storebanner"):
        target = args[0]
        if target not in ("detail", "category") or not reply:
            raise ValueError("Balas pesan yang akan digunakan untuk category atau detail.")
        data = dict(target=target, id=number(args[1], 1))
        if cmd == "storebanner":
            if not reply.photo:
                raise ValueError("Balas foto banner.")
            return dict(data, file_id=reply.photo[-1].file_id)
        native = get_rich_message_payload(reply)
        if native:
            raw = json.dumps(clone_rich_message(native), ensure_ascii=False)
            if len(raw.encode()) > 128 * 1024:
                raise ValueError("Artikel maksimal 128 KiB.")
            return dict(data, rich=raw, html=None, entities=None)
        entities = reply.entities or reply.caption_entities or ()
        value = message_to_html(reply.text or reply.caption or "", entities)
        return dict(data, html=set_txt.validate_text(value), entities=entities_json(entities), rich=None)
    raise ValueError("Perintah tidak dikenal.")


def required(c, table, key, val):
    r = c.execute(f"SELECT * FROM {table} WHERE {key}=?", (val,)).fetchone()
    if not r:
        raise ValueError("Data tidak ditemukan.")
    return dict(r)


def update_fields(c, table, key, fields):
    # Column names are supplied only by parse() or by the internal product commands.
    names = [k for k in fields if k != key]
    assignments = ",".join(k + "=?" for k in names)
    if table in ("district_products", "district_categories"):
        assignments += ",updated_at=CURRENT_TIMESTAMP"
    c.execute(
        f"UPDATE {table} SET {assignments} WHERE {key}=?", [fields[k] for k in names] + [fields[key]]
    )


def mutate(c, cmd, data, uid):
    """Return the affected entity ID and old state for audit and stale-preview checks."""
    before = {}
    if cmd == "addcategory":
        ident = c.execute(
            "INSERT INTO district_categories(name,description,position) VALUES(:name,:description,:position)",
            data,
        ).lastrowid
    elif cmd in ("editcategory", "deletecategory"):
        ident = data["id"]
        before = required(c, "district_categories", "id", ident)
        update_fields(c, "district_categories", "id", data)
    elif cmd == "addproduct":
        ident = shop.add_product(**data, conn=c)
    elif cmd in ("storemeta", "setcategory", "district_stock"):
        ident = data["product_id"]
        before = required(c, "district_products", "product_id", ident)
        if (
            data.get("category_id")
            and not required(c, "district_categories", "id", data["category_id"])["active"]
        ):
            raise ValueError("Kategori nonaktif.")
        if cmd == "district_stock":
            shop.set_stock(ident, data["stock"], conn=c)
        else:
            update_fields(c, "district_products", "product_id", data)
    elif cmd == "shopsize":
        ident = 0
        r = c.execute("SELECT value FROM settings WHERE key='store_page_size'").fetchone()
        before = {"value": r[0] if r else "8"}
        c.execute(
            """INSERT INTO settings(key,value) VALUES('store_page_size',?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=CURRENT_TIMESTAMP""",
            (str(data["value"]),),
        )
    elif cmd in ("storetext", "storebanner"):
        ident, kind = data["id"], data["target"]
        if kind == "category":
            required(c, "district_categories", "id", ident)
        else:
            required(c, "district_products", "product_id", ident)
        if cmd == "storebanner":
            r = c.execute(
                "SELECT file_id FROM sin_banners WHERE banner_type=? AND product_id=?", (kind, ident)
            ).fetchone()
            before = {"file_id": r[0] if r else None}
            if data["file_id"]:
                banners.save_banner(kind, data["file_id"], uid, ident, conn=c)
            else:
                c.execute("DELETE FROM sin_banners WHERE banner_type=? AND product_id=?", (kind, ident))
        else:
            target = f"{kind}:{ident}"
            r = c.execute("SELECT * FROM district_content WHERE target=?", (target,)).fetchone()
            before = dict(r) if r else {}
            c.execute(
                "INSERT OR REPLACE INTO district_content(target,rich,html,entities) VALUES(?,?,?,?)",
                (target, data["rich"], data["html"], data["entities"]),
            )
    elif cmd in ("flashsale", "editflash", "endflash"):
        if cmd != "flashsale":
            before = required(c, "district_sales", "id", data["id"])
        pid = data.get("product_id") or before["product_id"]
        product = required(c, "district_products", "product_id", pid)
        if cmd != "endflash":
            if data["price"] >= product["price"] or data["ends_at"] <= data["starts_at"]:
                raise ValueError("Harga promo harus lebih rendah dan waktu selesai harus sesudah mulai.")
            if c.execute(
                """SELECT 1 FROM district_sales WHERE product_id=? AND active AND id!=?
                   AND starts_at<? AND ends_at>? LIMIT 1""",
                (pid, data.get("id", 0), data["ends_at"], data["starts_at"]),
            ).fetchone():
                raise ValueError("Jadwal bertumpuk dengan promo aktif.")
        if cmd == "flashsale":
            ident = c.execute(
                """INSERT INTO district_sales(product_id,price,starts_at,ends_at,quota,per_user,stack)
                VALUES(:product_id,:price,:starts_at,:ends_at,:quota,:per_user,:stack)""",
                data,
            ).lastrowid
        else:
            ident = data["id"]
            update_fields(c, "district_sales", "id", data)
    elif cmd in ("district_voucher", "editvoucher", "offvoucher"):
        ident = data["code"]
        if cmd != "district_voucher":
            before = required(c, "district_vouchers", "code", ident)
        v = dict(before, **data)
        if (
            v["discount_type"] not in ("percent", "fixed")
            or v["discount_value"] <= 0
            or v["discount_type"] == "percent"
            and v["discount_value"] > 100
        ):
            raise ValueError("Pilih fixed atau percent dengan nilai diskon yang valid.")
        if v.get("starts_at") and v.get("expires_at") and v["expires_at"] <= v["starts_at"]:
            raise ValueError("Tanggal voucher tidak valid.")
        if v.get("category_id"):
            required(c, "district_categories", "id", v["category_id"])
        if v.get("product_id"):
            required(c, "district_products", "product_id", v["product_id"])
        if cmd == "district_voucher":
            shop.create_voucher(ident, v["discount_type"], v["discount_value"], conn=c)
        update_fields(c, "district_vouchers", "code", data)
    else:
        raise ValueError(EXPIRED)
    return ident, before


def process(cmd, data, uid, *, expected=None):
    with db.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        ident, before = mutate(c, cmd, data, uid)
        if expected is None:
            # Preview uses the same constraints and validation as commit.
            c.rollback()
            return before
        if before != expected:
            raise ValueError("Data telah berubah. Periksa dan ulangi perintah.")
        pid = data.get("product_id") or (
            ident if cmd == "addproduct" or data.get("target") in ("product", "detail") else 0
        )
        products._audit(uid, cmd, pid, before, dict(data, result_id=ident), conn=c)
        return ident


def label(key, val):
    if key in ("starts_at", "expires_at", "ends_at") and val:
        return timestamp(val)
    return str(val) if val is not None else "—"


async def propose(u, ctx, cmd, data):
    if not await products._guard_admin_private(u):
        return
    uid = u.effective_user.id
    ctx.user_data.pop("store_change", None)
    try:
        before = await asyncio.to_thread(process, cmd, data, uid)
    except (ValueError, sqlite3.IntegrityError) as exc:
        return await u.effective_message.reply_text(
            str(exc) if isinstance(exc, ValueError) else "Data duplikat atau tidak valid."
        )
    nonce = secrets.token_urlsafe(12)
    rows = [
        [
            action("Konfirmasi", "shopadmin:y:" + nonce, "success"),
            action("Batal", "shopadmin:n:" + nonce, "danger"),
        ]
    ]
    if cmd == "storetext":
        if data["rich"]:
            await set_txt.send_native_rich_message(ctx.bot, uid, json.loads(data["rich"]))
        else:
            await u.effective_message.reply_text(data["html"], parse_mode="HTML")
    if cmd == "storebanner" and data["file_id"]:
        await ctx.bot.send_photo(chat_id=uid, photo=data["file_id"])
    fields = [
        f"{k} · {label(k, v)}"
        for k, v in data.items()
        if k not in {"rich", "html", "entities", "file_id"}
    ]
    if cmd == "storebanner" and not data["file_id"]:
        fields.append("Hapus foto sampel")
    ctx.user_data["store_change"] = (nonce, uid, time.monotonic() + 300, cmd, data, before)
    return await u.effective_message.reply_text(
        "Pratinjau /" + cmd + "\n" + "\n".join(fields), reply_markup=build_keyboard(rows)
    )


async def confirm(u, ctx):
    q = u.callback_query
    draft = ctx.user_data.get("store_change")
    if (
        not products._admin(u)
        or not q.message
        or not re.fullmatch(r"shopadmin:[yn]:[\w-]{16}", q.data or "")
        or not products._private_update(u)
        or q.message.chat_id != q.from_user.id
        or u.effective_user.id != q.from_user.id
        or not draft
        or draft[0] != q.data.split(":")[-1]
        or draft[1] != q.from_user.id
        or draft[2] < time.monotonic()
    ):
        return await q.answer(EXPIRED, show_alert=True)
    ctx.user_data.pop("store_change")
    await q.answer()
    if q.data.startswith("shopadmin:n:"):
        return await q.edit_message_text("Perubahan dibatalkan.")
    _, uid, _, cmd, data, before = draft
    try:
        ident = await asyncio.to_thread(process, cmd, data, uid, expected=before)
        text = "✅ Perubahan tersimpan" + (f" · {ident}" if ident else "")
    except (ValueError, sqlite3.IntegrityError) as exc:
        text = str(exc) if isinstance(exc, ValueError) else "Data duplikat atau tidak valid."
    await q.edit_message_text(text)


def quota(value, paid, held):
    remaining = max(0, value - paid - held) if value else "Tanpa batas"
    return f"Lunas {paid} · Ditahan {held} · Sisa {remaining}"


def report(cmd, args):
    with db.connection() as c:
        if cmd == "productstats":
            pid = number(args[0], 1)
            p = required(c, "district_products", "product_id", pid)
            orders, units = c.execute(
                f"""SELECT count(DISTINCT o.order_ref),coalesce(sum(i.quantity),0)
                    FROM {store.VERIFIED} WHERE i.product_id=?""",
                (pid,),
            ).fetchone()
            return f"#{pid} {p['name']}\nPesanan lunas {orders} · Terjual {units}\nStok {p['stock']} · {rupiah(p['price'])}"
        if cmd == "voucherstats":
            v = required(c, "district_vouchers", "code", args[0].upper())
            held = c.execute(
                f"SELECT count(*) FROM district_orders WHERE status IN {store.PENDING} AND voucher_code=?",
                (v["code"],),
            ).fetchone()[0]
            return "\n".join(
                [quota(v["max_uses"], v["used_count"], held)]
                + [f"{k} · {label(k, x)}" for k, x in v.items()]
            )
        if cmd == "flashstats":
            rows = c.execute(
                f"""SELECT s.id,p.name,s.price,s.starts_at,s.ends_at,s.quota,s.active,
                coalesce(sum(CASE WHEN o.status IN {store.PAID} THEN i.quantity END),0) paid,
                coalesce(sum(CASE WHEN o.status IN {store.PENDING} THEN i.quantity END),0) held
                FROM district_sales s JOIN district_products p ON p.product_id=s.product_id
                LEFT JOIN district_order_items i ON i.sale_id=s.id LEFT JOIN district_orders o USING(order_ref)
                WHERE (?=0 OR s.id=?) GROUP BY s.id ORDER BY s.id DESC LIMIT 10""",
                (number(args[0], 1) if args else 0,) * 2,
            )
            return (
                "\n".join(
                    f"#{r['id']} {r['name']} · {rupiah(r['price'])} · aktif={r['active']}\n"
                    f"{timestamp(r['starts_at'])} – {timestamp(r['ends_at'])}\n{quota(r['quota'], r['paid'], r['held'])}"
                    for r in rows
                )
                or "Promo tidak ditemukan."
            )
        if cmd == "categories":
            page = number(args[0], 1) if args else 1
            rows = c.execute(
                "SELECT * FROM district_categories ORDER BY position,id LIMIT 12 OFFSET ?",
                ((page - 1) * 12,),
            )
            return (
                "\n".join(
                    f"#{r['id']} {r['name']} · urutan {r['position']} · aktif={r['active']}"
                    for r in rows
                )
                or "Data kosong."
            )
        parts = " ".join(args).split("|")
        page = number(parts[1].strip(), 1) if len(parts) > 1 else 1
        c.create_function("fold", 1, str.casefold)
        rows = c.execute(
            """SELECT p.* FROM district_products p LEFT JOIN district_categories c ON p.category_id=c.id
            WHERE instr(fold(p.name||' '||p.product_id||' '||p.keywords||' '||coalesce(c.name,'')),?)>0
            ORDER BY p.product_id LIMIT 12 OFFSET ?""",
            (parts[0].strip().casefold(), (page - 1) * 12),
        )
        return (
            "\n".join(
                f"#{r['product_id']} {r['name']} · {rupiah(r['price'])} · stok {r['stock']} · aktif={r['active']} · tampil={r['visible']}"
                for r in rows
            )
            or "Produk tidak ditemukan."
        )


async def command(u, ctx):
    if not await products._guard_admin_private(u):
        return
    cmd = u.effective_message.text.split()[0].split("@")[0][1:].lower()
    try:
        if cmd in READ:
            return await u.effective_message.reply_text(await asyncio.to_thread(report, cmd, ctx.args))
        data = parse(cmd, ctx.args, getattr(u.effective_message, "reply_to_message", None))
        await propose(u, ctx, cmd, data)
    except (IndexError, ValueError, OverflowError) as exc:
        error = str(exc) if isinstance(exc, ValueError) else "Parameter tidak valid."
        usage = GUIDE.get(cmd, ("ID STOK",))[0]
        await u.effective_message.reply_text(f"{error}\n/{cmd} {usage}")


def register(app):
    app.add_handler(CommandHandler([cmd for cmd in GUIDE if cmd != "district_voucher"], command))
    app.add_handler(CallbackQueryHandler(confirm, pattern=r"^shopadmin:[yn]:[\w-]{16}$"))
