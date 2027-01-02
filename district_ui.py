"""Private store navigation. All amounts and privileges come from the server."""

import asyncio
import html
import json
import re
import time
from contextlib import suppress

from telegram.error import TelegramError

import cashback
import district_store as store
import set_txt
import sin_banners as banners
import sin_district as shop
import sin_fileshare_db as db
import sin_hub as hub
import sin_support
from keyboard_layout import action, build_keyboard, navigation
from sin_ui import EXPIRED, page_bounds, rupiah

esc = html.escape


def btn(mode, label, route, style="primary"):
    return action(label, f"hub:s:{mode}:{route}", style)


def back(mode, page):
    return f"hub:{mode}:{page}"


def pager(page, pages, link):
    buttons = []
    if page:
        buttons.append(action("⬅️ Sebelumnya", link(page - 1)))
    if page + 1 < pages:
        buttons.append(action("Berikutnya ➡️", link(page + 1)))
    return [buttons] if buttons else []


async def screen(u, ctx, key, text, rows, target=None, ident=0, values=None):
    """Keep dynamic details, stored rich copy and actions in the same message."""
    user = u.effective_user
    markup = build_keyboard(rows)
    content = None
    banner, bid = key, None
    if target and ident:
        with db.connection() as c:
            content = c.execute(
                "SELECT rich,html FROM district_content WHERE target=?", (f"{target}:{ident}",)
            ).fetchone()
        if banners.get_banner(target, ident):
            banner, bid = target, ident
    native = json.loads(content["rich"]) if content and content["rich"] else None
    if not content:
        native = set_txt.get_native_rich_message(key)
    if native:
        sent = await set_txt.send_template_message(
            ctx.bot,
            user.id,
            key,
            user,
            context=values,
            reply_markup=markup,
            native=native,
            banner_key=banner,
            banner_id=bid,
            extra=text,
        )
        if u.callback_query and not hub.invoice_message(user.id, u.callback_query.message.message_id):
            with suppress(TelegramError):
                await u.callback_query.message.edit_reply_markup(reply_markup=None)
        return sent
    title = (
        set_txt.render_html(content["html"], user, ctx.bot, values)
        if content
        else set_txt.render_text(key, user, ctx.bot, values)
    )
    edit = bool(
        u.callback_query and not hub.invoice_message(user.id, u.callback_query.message.message_id)
    )
    body = title + "\n\n" + text if text else title
    if len(body.encode("utf-16-le")) > 8192:
        await banners.render_page(u, ctx, banner, title, None, edit=edit, product_id=bid)
        return await ctx.bot.send_message(
            chat_id=user.id, text=text, parse_mode="HTML", reply_markup=markup
        )
    return await banners.render_page(u, ctx, banner, body, markup, edit=edit, product_id=bid)


def cart_state(uid, code):
    with db.connection() as c:
        c.execute("BEGIN")
        ids = store.cart_ids(c, uid)
        if not ids:
            return [], None, ""
        try:
            snap = store.snapshot(c, uid, ids, code, False)
            return snap["lines"], snap, ""
        except ValueError as exc:
            return store.products(c, uid, ids), None, str(exc)


def totals(d, full=False):
    text = (
        f"Subtotal · {rupiah(d['regular'])}\nDiskon produk · {rupiah(d['regular'] - d['subtotal'])}"
        f"\nVoucher · {esc(d['voucher'] or '—')} · {rupiah(d['discount'])}"
        f"\nCashback dipakai · {rupiah(d['used'])}"
    )
    if full:
        text += (
            f"\nSaldo tersedia · {rupiah(d['balance'])}\nSisa saldo · {rupiah(d['balance'] - d['used'])}"
        )
        if cashback.setting("enabled") == "ON":
            text += f"\nEstimasi cashback · {rupiah(cashback.calculate_earned(d['total']))}"
    return text + f"\n<b>Total bayar · {rupiah(d['total'])}</b>"


def badge(p):
    if p["stock"] == 0:
        return "HABIS"
    if p["sale_id"]:
        return "PROMO"
    if p["bestseller"]:
        return "TERLARIS"
    if 0 < p["stock"] <= 3:
        return "STOK TERBATAS"
    return "BARU" if p["fresh"] else ""


async def catalog(u, ctx, mode, index):
    uid = u.effective_user.id
    data = ctx.user_data
    data["district_cart_mode"] = mode
    data.pop("store_quote", None)
    pref = await asyncio.to_thread(store.preference, uid, mode)
    products, count, page, pages = await asyncio.to_thread(store.catalog, uid, mode, index, prefs=pref)
    data[mode + "_page"] = page
    category = None
    if pref["category"]:
        with db.connection() as c:
            category = c.execute(
                "SELECT * FROM district_categories WHERE active AND id=?", (pref["category"],)
            ).fetchone()
        if not category:
            await asyncio.to_thread(store.preference, uid, mode, category=0)
            return await catalog(u, ctx, mode, 0)
    title = esc(category["name"]) if category else "Semua produk"
    text = f"Kategori · {title}\n{count} produk · Halaman {page + 1}/{pages} · {store.FILTERS[pref['filter']]}"
    if pref["filter"] == "best" or pref["sort"] == "best":
        text += (
            "\nPeriode · "
            + {"today": "Hari ini", "7": "7 hari", "30": "30 hari", "all": "Semua waktu"}[pref["period"]]
        )
    if category and category["description"]:
        text += "\n" + esc(category["description"])
    if pref["search"]:
        text += "\nPencarian · " + esc(pref["search"])
    bulk = mode == "bulk"
    chosen = set()
    if bulk:
        lines, snap, notice = await asyncio.to_thread(cart_state, uid, data.get("voucher_bulk"))
        chosen = {p["product_id"] for p in lines}
        text += f"\n\nDipilih · {len(chosen)} produk\n" + (
            totals(snap) if snap else esc(notice or "Total bayar · Rp0")
        )
    if not products:
        text += "\n\nBelum ada produk yang cocok."
    rows = []
    for p in products:
        pid = p["product_id"]
        selected = pid in chosen
        label = ("✓ " if selected else "") + p["name"][:32] + " · " + rupiah(p["price"])
        if p["stock"] > 0:
            label += f" · Stok {p['stock']}"
        if badge(p):
            label += " · " + badge(p)
        if p["saved_price"] is not None and p["saved_price"] != p["price"]:
            label += " ↕"
        route = f"hub:item:{page}:{pid}"
        if bulk:
            route = (
                f"hub:pick:{page}:{pid}:{int(not selected)}"
                if (selected or p["stock"]) and pref["filter"] != "fav"
                else f"hub:s:bulk:detail:{page}:{pid}"
            )
        rows.append([action(label, route, "success" if selected or not bulk else "primary")])
    rows += pager(page, pages, lambda n: back(mode, n))
    rows += [
        [btn(mode, "🔎 Cari produk", "search"), btn(mode, "Kategori", "cats:0")],
        [btn(mode, "Filter & urut", "filters"), btn(mode, "❤️ Favorit", "fav")],
    ]
    if pref["search"]:
        rows.append([btn(mode, "Reset pencarian", "resetsearch")])
    if any(pref[k] != v for k, v in store.DEFAULT.items() if k != "search"):
        rows.append([btn(mode, "Reset filter", "resetfilter")])
    if bulk:
        rows += [
            [btn(mode, "Lihat keranjang", "cart:0")],
            [btn(mode, "Gunakan voucher", "voucher")],
            [action("Checkout", "bulk:checkout", "success")],
            [action("Kosongkan pilihan", f"hub:clear:{page}", "danger")],
        ]
    previous = "hub:profile" if data.get("store_from_profile") and not bulk else None
    if not previous and pref != store.DEFAULT:
        previous = f"hub:s:{mode}:reset"
    rows += navigation(previous, refresh=back(mode, page))
    return await screen(
        u, ctx, "bulkvip" if bulk else "listvip", text, rows, "category", pref["category"]
    )


async def detail(u, ctx, mode, page, pid):
    uid = u.effective_user.id
    try:
        p = await asyncio.to_thread(store.product, uid, pid)
    except ValueError as exc:
        return await screen(u, ctx, "preview", str(exc), navigation(back(mode, page)))
    ctx.user_data["district_cart_mode"] = mode
    ctx.user_data.pop("store_quote", None)
    text = f"<b>{esc(p['name'])}</b> · #{pid}\n{esc(p['description'])}\n"
    for field, label in (("category", "Kategori"), ("duration", "Masa akses"), ("terms", "Ketentuan")):
        if p[field]:
            text += f"\n{label} · {esc(p[field])}"
    text += "\nHarga normal · " + rupiah(p["regular_price"])
    if p["sale_id"]:
        saved = p["regular_price"] - p["price"]
        text += f"\n<b>Promo · {rupiah(p['price'])}</b>\nHemat {rupiah(saved)} ({saved * 100 // p['regular_price']}%)"
    if p["saved_price"] is not None and p["saved_price"] != p["price"]:
        text += "\nSaat difavoritkan · " + rupiah(p["saved_price"])
    stock = "Tanpa batas" if p["stock"] < 0 else str(p["stock"])
    text += f"\nStok · {stock} · Terjual {p['sales']}\n{badge(p)}"
    rows = []
    if banners.get_banner("product", pid):
        rows.append([btn(mode, "Lihat sample", f"sample:{page}:{pid}")])
    cancel = back(mode, page)
    if not p["stock"]:
        with db.connection() as c:
            watching = c.execute(
                "SELECT 1 FROM district_alerts WHERE user_id=? AND product_id=? AND state='pending'",
                (uid, pid),
            ).fetchone()
        rows.append(
            [
                btn(
                    mode,
                    "Berhenti notifikasi" if watching else "Beritahu saya",
                    f"watch:{page}:{pid}:{int(not watching)}",
                )
            ]
        )
    elif mode == "listvip":
        token = await asyncio.to_thread(shop.create_product_confirmation, uid, pid, p["price"])
        ctx.user_data["store_confirmation"] = (page, token)
        text += "\n\n<b>KONFIRMASI PEMBELIAN</b>\nPeriksa ringkasan sebelum membuat invoice."
        rows.append([btn(mode, "Beli sekarang", f"buy:{page}:{token}", "success")])
        cancel = f"hub:cancel:{page}:{token}"
    else:
        selected = str(pid) in shop.get_cart_items(uid, "bulk")
        rows.append(
            [
                action(
                    "Hapus pilihan" if selected else "Pilih produk",
                    f"hub:pick:{page}:{pid}:{int(not selected)}",
                )
            ]
        )
    fav = p["saved_price"] is not None
    rows.append(
        [btn(mode, "Hapus favorit" if fav else "Tambah favorit", f"star:{page}:{pid}:{int(not fav)}")]
    )
    related = await asyncio.to_thread(store.catalog, uid, mode, related=p, prefs=store.DEFAULT)
    for other in related[0]:
        if not other["repeatable"]:
            try:
                if not await shop.can_join(ctx.bot, uid, other):
                    continue
            except TelegramError:
                continue
        rows.append(
            [
                btn(
                    mode,
                    "Rekomendasi · " + other["name"][:25] + " · " + rupiah(other["price"]),
                    f"detail:{page}:{other['product_id']}",
                )
            ]
        )
    rows += navigation(cancel, f"hub:s:{mode}:detail:{page}:{pid}")
    return await screen(
        u,
        ctx,
        "preview",
        text,
        rows,
        "detail",
        pid,
        dict(
            product_name=p["name"],
            price=rupiah(p["price"]),
            status="Tersedia" if p["stock"] else "Habis",
        ),
    )


def listing(lines, page):
    index, pages = page_bounds(page, len(lines), 8)
    subset = lines[index * 8 : index * 8 + 8]
    text = "\n".join(
        f"{i}. {esc(p['name'][:64])} · {rupiah(p['price'])}" for i, p in enumerate(subset, 1 + index * 8)
    )
    return index, pages, subset, text


async def cart(u, ctx, index):
    uid = u.effective_user.id
    lines, snap, error = await asyncio.to_thread(cart_state, uid, ctx.user_data.get("voucher_bulk"))
    page, pages, subset, text = listing(lines, index)
    origin = ctx.user_data.get("bulk_page", 0)
    rows = []
    for p in subset:
        pid = p["product_id"]
        rows.append(
            [
                btn("bulk", p["name"][:32], f"detail:{origin}:{pid}"),
                btn("bulk", "Hapus", f"remove:{page}:{pid}", "danger"),
            ]
        )
    text = (text or "Keranjang masih kosong.") + "\n\n" + (totals(snap) if snap else esc(error))
    rows += pager(page, pages, lambda n: f"hub:s:bulk:cart:{n}")
    if lines:
        rows.append([btn("bulk", "Gunakan voucher", "voucher")])
        if ctx.user_data.get("voucher_bulk"):
            rows.append([btn("bulk", "Lepas voucher", "drop")])
        rows.append([action("Checkout", "bulk:checkout", "success")])
    return await screen(
        u, ctx, "cart", text, rows + navigation(back("bulk", origin), f"hub:s:bulk:cart:{page}")
    )


async def summary(u, ctx, mode, page, confirmation=None, use_cash=False, *, existing=None, index=0):
    uid = u.effective_user.id
    try:
        if existing:
            token = existing
            with db.connection() as c:
                row, d = store.load_quote(c, uid, token)
            mode, page, confirmation = row["mode"], row["page"], row["confirmation"]
        else:
            token, d = await asyncio.to_thread(
                store.quote,
                uid,
                mode,
                confirmation,
                page,
                ctx.user_data.get("voucher_" + mode),
                use_cash,
            )
    except ValueError as exc:
        rows = [[btn(mode, "Lepas voucher", "drop")]] if ctx.user_data.get("voucher_" + mode) else []
        return await screen(u, ctx, "checkout", esc(str(exc)), rows + navigation(back(mode, page)))
    ctx.user_data["store_quote"] = token
    idx, pages, _, text = listing(d["lines"], index)
    text += (
        "\n\n"
        + totals(d, True)
        + "\nQRIS · KiPay\nJika ada kode unik atau biaya tambahan, konfirmasikan total akhir sebelum melihat QRIS."
    )
    if mode == "bulk":
        text += "\nProduk yang dipesan akan dihapus dari keranjang setelah QRIS dikirim."
    rows = pager(idx, pages, lambda n: f"hub:s:{mode}:more:{n}:{token}")
    rows.append([btn(mode, "Gunakan voucher", "voucher:" + token)])
    if d["voucher"]:
        rows.append([btn(mode, "Lepas voucher", "drop:" + token)])
    if d["available"]:
        rows.append([btn(mode, "Lepas cashback" if d["used"] else "Gunakan cashback", "cash:" + token)])
    if 1000 <= d["total"] <= 100_000_000:
        rows.append([btn(mode, "Konfirmasi & bayar", "pay:" + token, "success")])
    else:
        text += "\nNominal QRIS harus Rp1.000–Rp100.000.000."
    rows.append(
        [btn(mode, "⬅️ Kembali", "leave:" + token), btn(mode, "Batal", "cancel:" + token, "danger")]
    )
    return await screen(
        u,
        ctx,
        "checkout",
        text,
        rows + navigation(),
        values=dict(
            product_name=d["lines"][0]["name"] if mode == "listvip" else "BORONG VIP",
            price=rupiah(d["total"]),
            cashback_balance=rupiah(d["balance"]),
        ),
    )


def approval_buttons(order):
    ref = order["order_ref"]
    token = order["qr_consent"]
    return [
        [btn(order["checkout_mode"], "Setuju & lihat QRIS", f"accept:{ref}:{token}", "success")],
        [action("Batalkan pesanan", f"district:cancel:{ref}", "danger")],
    ]


async def consent(query, ctx, order, invoice):
    from types import SimpleNamespace

    update = SimpleNamespace(
        effective_user=query.from_user,
        callback_query=query,
        effective_message=query.message,
        effective_chat=SimpleNamespace(id=query.from_user.id),
    )
    unique = invoice.get("unique_code", 0)
    fee = invoice["amount"] - order["total"] - unique
    text = (
        f"Pesanan <code>{order['order_ref']}</code> · KiPay QRIS\n"
        f"Total pesanan · {rupiah(order['total'])}\nKode unik · {rupiah(unique)}\n"
        f"Biaya pembeli · {rupiah(fee)}\n<b>Total akhir · {rupiah(invoice['amount'])}</b>\n"
        "Nominal berubah. Setujui total akhir untuk melihat QRIS."
    )
    return await screen(
        update,
        ctx,
        "checkout",
        text,
        approval_buttons(order) + navigation(),
        values=dict(order_id=order["order_ref"], price=rupiah(invoice["amount"])),
    )


async def apply_code(u, ctx, code, token=None):
    uid = u.effective_user.id
    token = token or ctx.user_data.get("store_quote")
    mode = ctx.user_data.get("district_cart_mode", "bulk")
    try:
        if not hub.allowed(u) or not 1 <= len(code) <= 64:
            raise ValueError("Kode voucher tidak valid.")
        with db.connection() as c:
            if token:
                row, d = store.load_quote(c, uid, token)
                mode = row["mode"]
                ids = {str(p["product_id"]): 1 for p in d["lines"]}
            elif mode == "listvip" and ctx.user_data.get("store_confirmation"):
                page, confirmation = ctx.user_data["store_confirmation"]
                session = shop.get_product_confirmation(confirmation, uid)
                if not session or session["status"] != "pending":
                    raise ValueError(EXPIRED)
                ids = {str(session["product_id"]): 1}
            else:
                mode = "bulk"
                ids = store.cart_ids(c, uid)
            store.calculate(c, uid, ids, code)
        ctx.user_data["voucher_" + mode] = code.upper()
        if token:
            return await summary(u, ctx, mode, row["page"], row["confirmation"], bool(d["used"]))
        if mode == "listvip":
            return await summary(u, ctx, mode, page, confirmation)
        return await cart(u, ctx, 0)
    except ValueError as exc:
        return await screen(u, ctx, "checkout", esc(str(exc)), navigation(back(mode, 0)))


async def receive(u, ctx):
    owner, deadline, kind, mode, token = ctx.user_data.pop("store_input")
    if owner != u.effective_user.id or deadline <= time.monotonic() or not hub.allowed(u):
        return await u.effective_message.reply_text(EXPIRED)
    term = u.effective_message.text.strip()
    if not 1 <= len(term) <= 64:
        return await u.effective_message.reply_text("Gunakan 1–64 karakter.")
    if kind == "voucher":
        return await apply_code(u, ctx, term, token)
    await asyncio.to_thread(store.preference, owner, mode, search=term)
    return await catalog(u, ctx, mode, 0)


async def categories(u, ctx, mode, index):
    with db.connection() as c:
        count = c.execute("SELECT count(*) FROM district_categories WHERE active").fetchone()[0]
        page, pages = page_bounds(index, count, 8)
        cats = c.execute(
            "SELECT id,name FROM district_categories WHERE active ORDER BY position,id LIMIT 8 OFFSET ?",
            (8 * page,),
        ).fetchall()
    rows = [[btn(mode, "Semua produk", "cat:0")]] + [
        [btn(mode, r["name"], f"cat:{r['id']}")] for r in cats
    ]
    rows += pager(page, pages, lambda n: f"hub:s:{mode}:cats:{n}")
    return await screen(
        u,
        ctx,
        "categories",
        f"Pilih kategori · {page + 1}/{pages}",
        rows + navigation(back(mode, ctx.user_data.get(mode + "_page", 0))),
    )


async def route(u, ctx, route):
    uid = u.effective_user.id
    try:
        mode, op, *args = route.split(":")
        if mode not in ("bulk", "listvip") or len(route) > 58:
            raise ValueError(EXPIRED)
        origin = ctx.user_data.get(mode + "_page", 0)
        if op in ("search", "voucher"):
            if any(
                ctx.user_data.get(k)
                for k in (
                    "set_txt_pending",
                    "product_admin_pending_change",
                    "xap_user_search",
                    "xap_broadcast_input",
                    "cashback_rate_input",
                    "cashback_setting_input",
                    "cashback_admin_input",
                    "sin_batch_upload",
                    "sin_pending_banner",
                    "share_input",
                )
            ) or sin_support.current(u):
                return await screen(
                    u, ctx, "search", "Selesaikan input sebelumnya.", navigation(back(mode, origin))
                )
            ctx.user_data["store_input"] = (
                uid,
                time.monotonic() + 300,
                op,
                mode,
                args[0] if args else None,
            )
            ctx.user_data["district_cart_mode"] = mode
            return await screen(
                u,
                ctx,
                "search",
                "Kirim "
                + ("kode voucher" if op == "voucher" else "nama, ID atau kata kunci produk")
                + " dalam lima menit.",
                [[action("Batal", back(mode, origin), "danger")]],
            )
        if op == "filters":
            rows = [[btn(mode, label, "filter:" + key)] for key, label in store.FILTERS.items()]
            rows += [
                [btn(mode, label, "sort:" + key)]
                for key, label in zip(
                    ("low", "high", "az", "za", "new", "best"),
                    ("Harga terendah", "Harga tertinggi", "Nama A–Z", "Nama Z–A", "Terbaru", "Terlaris"),
                )
            ]
            rows += [
                [btn(mode, "Terlaris · " + label, "period:" + key)]
                for key, label in zip(store.PERIOD, ("Hari ini", "7 hari", "30 hari", "Semua waktu"))
            ]
            return await screen(
                u,
                ctx,
                "filter",
                "Pilih filter, urutan atau periode.",
                rows + [[btn(mode, "Reset", "reset")]] + navigation(back(mode, origin)),
            )
        if op == "accept" and len(args) == 2:
            return await shop.approve_qr(u, ctx, mode, *args)
        if op == "pay":
            return await shop.issue_invoice(u.callback_query, ctx, args[0], mode)
        if op in ("cash", "leave", "cancel", "drop", "more") and args:
            token = args[-1]
            with db.connection() as c:
                row, d = store.load_quote(c, uid, token)
                if row["mode"] != mode:
                    raise ValueError(EXPIRED)
                if op in ("leave", "cancel"):
                    c.execute("DELETE FROM district_quotes WHERE token=?", (token,))
            if op == "more":
                return await summary(u, ctx, mode, row["page"], existing=token, index=int(args[0]))
            if op in ("cancel", "leave"):
                ctx.user_data.pop("store_quote", None)
                if row["confirmation"]:
                    shop.cancel_product_session(row["confirmation"], uid)
                    if op == "leave":
                        return await detail(u, ctx, mode, row["page"], d["lines"][0]["product_id"])
                return await catalog(u, ctx, mode, row["page"])
            if op == "drop":
                ctx.user_data.pop("voucher_" + mode, None)
            elif not d["voucher"]:
                ctx.user_data.pop("voucher_" + mode, None)
            else:
                ctx.user_data["voucher_" + mode] = d["voucher"]
            return await summary(
                u,
                ctx,
                mode,
                row["page"],
                row["confirmation"],
                not d["used"] if op == "cash" else bool(d["used"]),
            )
        if op == "buy" and mode == "listvip":
            return await summary(u, ctx, mode, int(args[0]), args[1])
        if op in ("filter", "sort", "period"):
            change = {op: args[0]}
            if op == "period" or change.get("filter") == "best":
                change.update(filter="best", sort="best")
            await asyncio.to_thread(store.preference, uid, mode, **change)
        elif op == "resetsearch":
            await asyncio.to_thread(store.preference, uid, mode, search="")
        elif op == "resetfilter":
            await asyncio.to_thread(
                store.preference, uid, mode, **{k: v for k, v in store.DEFAULT.items() if k != "search"}
            )
        elif op in ("reset", "fav"):
            ctx.user_data["store_from_profile"] = args == ["profile"]
            await asyncio.to_thread(
                store.preference,
                uid,
                mode,
                **dict(store.DEFAULT, filter="fav" if op == "fav" else "all"),
            )
        elif op == "drop":
            ctx.user_data.pop("voucher_" + mode, None)
        elif all(re.fullmatch("[0-9]{1,18}", s) for s in args):
            nums = list(map(int, args))
            if op == "cats":
                return await categories(u, ctx, mode, nums[0])
            if op == "cat":
                await asyncio.to_thread(store.preference, uid, mode, category=nums[0])
            elif op == "cart":
                return await cart(u, ctx, nums[0])
            elif op == "remove":
                await asyncio.to_thread(shop.toggle_cart_item, uid, "bulk", nums[1], False)
                return await cart(u, ctx, nums[0])
            elif op in ("detail", "star", "watch", "sample"):
                page, pid = nums[:2]
                if op in ("star", "watch"):
                    await asyncio.to_thread(
                        store.select, uid, pid, "fav" if op == "star" else "watch", bool(nums[2])
                    )
                if op == "sample":
                    item = await asyncio.to_thread(store.product, uid, pid)
                    if banners.get_banner("product", pid):
                        return await screen(
                            u,
                            ctx,
                            "sample",
                            "",
                            navigation(f"hub:s:{mode}:detail:{page}:{pid}"),
                            "product",
                            pid,
                            dict(product_name=item["name"], price=rupiah(item["price"])),
                        )
                return await detail(u, ctx, mode, page, pid)
            else:
                raise ValueError(EXPIRED)
        else:
            raise ValueError(EXPIRED)
        return await catalog(u, ctx, mode, 0)
    except (ValueError, IndexError, OverflowError):
        return await screen(u, ctx, "preview", EXPIRED, navigation())
