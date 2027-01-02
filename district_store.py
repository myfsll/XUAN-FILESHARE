"""Store queries. Order rows are the source of truth for held promotion and voucher slots."""

import json
import secrets
import time
from datetime import datetime, timezone

import sin_fileshare_db as db
from sin_ui import page_bounds, rupiah

PENDING = "('creating_payment','awaiting_payment','cancellation_requested')"
PAID = "('paid','preparing','delivering','delivery_failed','completed')"
LIVE = f"(o.status IN {PENDING} OR o.status IN {PAID})"
VERIFIED = f"""district_order_items i JOIN district_orders o USING(order_ref)
    JOIN payment_orders pay ON pay.order_ref=o.order_ref AND pay.user_id=o.user_id
    AND pay.trx_id=o.payment_trx_id AND pay.status='paid' AND pay.requested_amount=o.total
    AND o.status IN {PAID}"""
FILTERS = {
    "all": "Semua",
    "ready": "Tersedia",
    "promo": "Diskon",
    "new": "Baru",
    "best": "Terlaris",
    "fav": "Favorit",
}
SORT = {
    "default": "position,product_id",
    "low": "price",
    "high": "price DESC",
    "az": "fold(name)",
    "za": "fold(name) DESC",
    "new": "product_id DESC",
    "best": "sales DESC",
}
PERIOD = {
    "today": "datetime('now','+7 hours','start of day','-7 hours')",
    "7": "datetime('now','-7 days')",
    "30": "datetime('now','-30 days')",
    "all": "'1970-01-01'",
}
DEFAULT = dict(category=0, search="", sort="default", filter="all", period="all")


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS district_categories(
        id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL COLLATE NOCASE, description TEXT DEFAULT '',
        position INTEGER DEFAULT 0, active INTEGER DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    for table, additions in {
        "district_products": {
            "category_id": "INTEGER REFERENCES district_categories(id)",
            "keywords": "TEXT DEFAULT ''",
            "terms": "TEXT DEFAULT ''",
            "duration": "TEXT DEFAULT ''",
            "position": "INTEGER DEFAULT 0",
            "visible": "INTEGER DEFAULT 1",
            "repeatable": "INTEGER DEFAULT 1",
        },
        "district_orders": {
            "qr_consent": "TEXT",
            "checkout_mode": "TEXT",
            "delivered_units": "INTEGER NOT NULL DEFAULT 0",
        },
        "district_order_items": {"regular_price": "INTEGER", "sale_id": "INTEGER"},
        "district_vouchers": {
            "starts_at": "TEXT",
            "ceiling": "INTEGER DEFAULT 0",
            "per_user": "INTEGER DEFAULT 0",
            "product_id": "INTEGER",
            "category_id": "INTEGER",
            "first_only": "INTEGER DEFAULT 0",
        },
    }.items():
        names = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
        for name, spec in additions.items():
            if name not in names:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {spec}")
    for ddl in (
        """district_sales(id INTEGER PRIMARY KEY,product_id INTEGER NOT NULL REFERENCES district_products,
            price INTEGER NOT NULL CHECK(price>0), starts_at TEXT NOT NULL, ends_at TEXT NOT NULL,
            quota INTEGER DEFAULT 0, per_user INTEGER DEFAULT 0, stack INTEGER DEFAULT 0, active INTEGER DEFAULT 1)""",
        """district_preferences(user_id INTEGER, mode TEXT, data TEXT NOT NULL, PRIMARY KEY(user_id,mode))""",
        """district_favorites(user_id INTEGER, product_id INTEGER REFERENCES district_products,
            price INTEGER NOT NULL, PRIMARY KEY(user_id,product_id))""",
        """district_alerts(user_id INTEGER,product_id INTEGER REFERENCES district_products,state TEXT,
            due INTEGER DEFAULT 0, tries INTEGER DEFAULT 0, PRIMARY KEY(user_id,product_id))""",
        """district_quotes(token TEXT PRIMARY KEY,user_id INTEGER,mode TEXT,confirmation TEXT,
            page INTEGER, snapshot TEXT NOT NULL, expires INTEGER, consumed INTEGER DEFAULT 0)""",
        """district_content(target TEXT PRIMARY KEY,rich TEXT,html TEXT,entities TEXT)""",
    ):
        c.execute("CREATE TABLE IF NOT EXISTS " + ddl)
    for table, cols in (
        ("district_products", "active,visible,category_id,position"),
        ("district_sales", "product_id,active,starts_at,ends_at"),
        ("district_orders", "voucher_code,status,user_id"),
        ("district_order_items", "sale_id,order_ref"),
        ("district_order_items", "product_id,order_ref"),
        ("district_alerts", "state,due"),
        ("district_quotes", "user_id,mode,consumed"),
        ("district_product_confirmations", "user_id,status,created_at"),
        ("district_product_confirmations", "created_at"),
        ("district_quotes", "expires"),
    ):
        c.execute(f"CREATE INDEX IF NOT EXISTS idx13_{table}_{cols.split(',')[0]} ON {table}({cols})")


def preference(uid, mode, **updates):
    with db.connection() as c:
        if updates:
            c.execute("BEGIN IMMEDIATE")
        r = c.execute(
            "SELECT data FROM district_preferences WHERE user_id=? AND mode=?", (uid, mode)
        ).fetchone()
        pref = {**DEFAULT, **(json.loads(r[0]) if r else {}), **updates}
        if (
            pref["sort"] not in SORT
            or pref["filter"] not in FILTERS
            or pref["period"] not in PERIOD
            or len(pref["search"]) > 64
            or not isinstance(pref["category"], int)
        ):
            raise ValueError("Filter tidak valid.")
        if updates:
            c.execute(
                "INSERT OR REPLACE INTO district_preferences VALUES(?,?,?)",
                (uid, mode, json.dumps(pref)),
            )
        return pref


def utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# Quotas are read in the same write transaction as order creation. Expired/failed
# orders release their slots without a second counter or a per-product timer.
PRICES = f"""WITH offers AS (
    SELECT s.* FROM district_sales s
    WHERE s.active AND s.starts_at<=:now AND s.ends_at>:now
      AND (s.quota=0 OR s.quota>(SELECT coalesce(sum(i.quantity),0)
        FROM district_order_items i JOIN district_orders o USING(order_ref) WHERE i.sale_id=s.id AND {LIVE}))
      AND (s.per_user=0 OR s.per_user>(SELECT coalesce(sum(i.quantity),0)
        FROM district_order_items i JOIN district_orders o USING(order_ref)
        WHERE i.sale_id=s.id AND o.user_id=:uid AND {LIVE}))
), priced AS (
    SELECT p.product_id,p.name,p.description,p.price regular_price,p.stock,p.chat_id,p.created_at,
        p.terms,p.duration,p.keywords,p.position,p.repeatable,p.active,p.visible,
        c.name category,c.id category_id,s.id sale_id,s.stack,coalesce(s.price,p.price) price,
        f.price saved_price
    FROM district_products p LEFT JOIN district_categories c ON c.id=p.category_id AND c.active
    LEFT JOIN offers s ON s.product_id=p.product_id AND s.price<p.price
    LEFT JOIN district_favorites f ON f.product_id=p.product_id AND f.user_id=:uid
)"""


def catalog(uid, mode, index=0, *, product_id=None, related=None, size=None, prefs=None):
    p = prefs if prefs is not None else preference(uid, mode)
    size = max(1, min(12, int(size or db.get_setting("store_page_size", "8"))))
    args = dict(uid=uid, now=utc(), category=p["category"], word=p["search"].casefold())
    where = ["active=1", "visible=1"]
    sort = SORT[p["sort"]]
    period = PERIOD[p["period"]]
    if product_id is not None:
        where.append("product_id=:pid")
        args["pid"] = product_id
    elif related:
        args.update(pid=related["product_id"], category=related["category_id"], price=related["price"])
        where += [
            "stock!=0",
            "product_id!=:pid",
            f"""(repeatable=1 OR product_id NOT IN (SELECT i.product_id FROM district_order_items i
                    JOIN district_orders o USING(order_ref) WHERE o.user_id=:uid AND {LIVE}))""",
        ]
        sort = f"""(category_id IS :category AND :category IS NOT NULL) DESC,
            (category_id IN (SELECT other.category_id FROM district_order_items prev
                JOIN district_orders past USING(order_ref) JOIN district_products other ON prev.product_id=other.product_id
                WHERE past.user_id=:uid AND past.status IN {PAID} AND other.category_id IS NOT NULL)) DESC,
            sales DESC, abs(price-:price)"""
        size = 3
    else:
        if p["category"]:
            where.append("category_id=:category")
        if p["search"]:
            where.append(
                """instr(fold(name||' '||product_id||' '||coalesce(category,'')||' '||keywords),:word)>0"""
            )
        where.append(
            {
                "ready": "stock!=0",
                "promo": "sale_id IS NOT NULL",
                "fav": "saved_price IS NOT NULL",
                "best": "sales>0",
                "new": "created_at>=datetime('now','-7 days')",
                "all": "1",
            }[p["filter"]]
        )
    condition = " AND ".join(where)
    sql = (
        PRICES
        + f""", stats AS (
        SELECT i.product_id,sum(i.quantity) sales FROM {VERIFIED}
        WHERE coalesce(o.paid_at,pay.paid_at,o.created_at)>={period} GROUP BY i.product_id
    ), ranked AS (
        SELECT priced.*,coalesce(stats.sales,0) sales,
        priced.created_at>=datetime('now','-7 days') fresh,
        coalesce(stats.sales,0)>0 AND stats.sales=(SELECT max(sales) FROM stats) bestseller
        FROM priced LEFT JOIN stats USING(product_id)
    ) SELECT * FROM ranked x WHERE """
        + condition
    )
    with db.connection() as c:
        c.create_function("fold", 1, str.casefold)
        c.execute("BEGIN")
        # Detail and recommendation consumers need at most one small page.
        if product_id is not None or related:
            limit = 1 if product_id is not None else 3
            rows = [
                dict(r)
                for r in c.execute(
                    sql + f" ORDER BY {sort},product_id LIMIT :size", dict(args, size=limit)
                )
            ]
            return rows, len(rows), 0, 1
        # Do not aggregate the entire sales history twice on normal pages.
        if p["filter"] == "best":
            count_sql = "SELECT count(*) FROM (" + sql + ")"
        elif not p["category"] and not p["search"] and p["filter"] == "all":
            count_sql = "SELECT count(*) FROM district_products WHERE active=1 AND visible=1"
        else:
            count_sql = PRICES + " SELECT count(*) FROM priced WHERE " + condition
        count = c.execute(count_sql, args).fetchone()[0]
        page, pages = page_bounds(index, count, size)
        rows = c.execute(
            sql + f" ORDER BY {sort},product_id LIMIT :size OFFSET :offset",
            dict(args, size=size, offset=page * size),
        )
        return [dict(r) for r in rows], count, page, pages


def product(uid, pid):
    products = catalog(uid, "listvip", product_id=pid, prefs=DEFAULT)[0]
    if not products:
        raise ValueError("Produk tidak tersedia.")
    return products[0]


def select(uid, pid, kind, enabled):
    if not enabled:
        table = "district_favorites" if kind == "fav" else "district_alerts"
        with db.connection() as c:
            c.execute(f"DELETE FROM {table} WHERE user_id=? AND product_id=?", (uid, pid))
        return
    item = product(uid, pid)
    with db.connection() as c:
        if kind == "fav":
            c.execute(
                "INSERT OR IGNORE INTO district_favorites VALUES(?,?,?)", (uid, pid, item["price"])
            )
        elif item["stock"] == 0:
            c.execute(
                """INSERT INTO district_alerts(user_id,product_id,state) VALUES(?,?,'pending')
                ON CONFLICT(user_id,product_id) DO UPDATE SET state='pending',due=0,tries=0
                WHERE state NOT IN ('sending','pending')""",
                (uid, pid),
            )


def cart_ids(c, uid):
    return {
        str(r[0]): 1
        for r in c.execute(
            """SELECT product_id FROM district_cart_items
                 WHERE mode='bulk' AND user_id=? ORDER BY product_id""",
            (uid,),
        )
    }


def products(c, uid, cart):
    args = dict(uid=uid, now=utc())
    args.update({f"p{i}": int(pid) for i, pid in enumerate(cart)})
    keys = ",".join(f":p{i}" for i in range(len(cart)))
    rows = c.execute(
        PRICES
        + f""" SELECT x.*,CASE WHEN NOT repeatable THEN EXISTS (
        SELECT 1 FROM district_order_items i JOIN district_orders o USING(order_ref)
        WHERE o.user_id=:uid AND i.product_id=x.product_id AND {LIVE}) ELSE 0 END owned
        FROM priced x WHERE product_id IN ({keys}) ORDER BY product_id""",
        args,
    )
    return [dict(r) for r in rows]


def voucher(c, code, subtotal, uid, items):
    if not code:
        return 0, None
    v = c.execute(
        "SELECT * FROM district_vouchers WHERE code=? AND active=1", (code.upper(),)
    ).fetchone()
    if not v:
        raise ValueError("Kode voucher tidak ditemukan atau tidak aktif.")
    now = utc()
    if v["starts_at"] and v["starts_at"] > now or v["expires_at"] and v["expires_at"] <= now:
        raise ValueError("Voucher di luar masa berlaku.")
    held, personal = c.execute(
        f"""SELECT count(CASE WHEN o.status IN {PENDING} THEN 1 END),
        count(CASE WHEN o.user_id=? THEN 1 END) FROM district_orders o
        WHERE voucher_code=? AND {LIVE}""",
        (uid, v["code"]),
    ).fetchone()
    if (v["max_uses"] and held + v["used_count"] >= v["max_uses"]) or (
        v["per_user"] and personal >= v["per_user"]
    ):
        raise ValueError("Kuota voucher sudah habis.")
    if (
        v["first_only"]
        and c.execute(
            f"SELECT 1 FROM district_orders o WHERE user_id=? AND {LIVE} LIMIT 1", (uid,)
        ).fetchone()
    ):
        raise ValueError("Voucher khusus pembelian pertama. Periksa pesanan aktif.")
    eligible = sum(
        p["price"] * qty
        for p, qty in items
        if (not v["product_id"] or v["product_id"] == p["product_id"])
        and (not v["category_id"] or v["category_id"] == p["category_id"])
        and (not p["sale_id"] or p["stack"])
    )
    if not eligible:
        raise ValueError("Voucher tidak berlaku untuk pilihan atau promo ini.")
    if eligible < v["min_total"]:
        raise ValueError("Minimal belanja yang memenuhi syarat " + rupiah(v["min_total"]))
    amount = (
        eligible * v["discount_value"] // 100 if v["discount_type"] == "percent" else v["discount_value"]
    )
    return min(subtotal, eligible, amount, v["ceiling"] or eligible), dict(v)


def calculate(c, uid, cart, code=None):
    if not cart:
        raise ValueError("Keranjang masih kosong.")
    rows = products(c, uid, cart)
    if len(rows) != len(cart):
        raise ValueError("Produk tidak tersedia.")
    items = []
    for p in rows:
        qty = int(cart[str(p["product_id"])])
        if not p["active"] or not p["visible"] or not 1 <= qty <= 20:
            raise ValueError(f"Produk #{p['product_id']} tidak tersedia.")
        if p["stock"] != -1 and p["stock"] < qty:
            raise ValueError(f"Stok {p['name']} tidak mencukupi.")
        if p["sale_id"] and qty != 1:
            raise ValueError("Promo hanya mendukung satu pilihan per produk.")
        if not p["repeatable"] and (qty != 1 or p["owned"]):
            raise ValueError(f"{p['name']} sudah dibeli atau sedang dipesan.")
        items.append((p, qty))
    subtotal = sum(p["price"] * q for p, q in items)
    discount, v = voucher(c, code, subtotal, uid, items)
    return items, subtotal, discount, v


def snapshot(c, uid, cart, code, use_cash, *, calculated=None):
    import cashback

    items, subtotal, discount, v = calculated or calculate(c, uid, cart, code)
    wallet = c.execute(
        """SELECT balance-coalesce((SELECT sum(amount) FROM cashback_reservations r
        WHERE r.user_id=w.user_id AND state='RESERVED' AND reservation_mode='DEFERRED'),0)
        FROM cashback_wallets w WHERE user_id=?""",
        (uid,),
    ).fetchone()
    balance = max(0, wallet[0] if wallet else 0)
    available = 0
    policy = {
        **cashback.DEFAULTS,
        **{
            r[0][9:]: r[1]
            for r in c.execute(
                "SELECT key,value FROM settings WHERE key IN ('cashback_enabled','cashback_use_enabled','cashback_minimum_balance')"
            )
        },
    }
    if (
        policy["enabled"] == "ON"
        and policy["use_enabled"] == "ON"
        and balance >= int(policy["minimum_balance"])
    ):
        available = min(balance, max(0, subtotal - discount - 1000))
    used = available if use_cash else 0
    lines = [
        {
            k: p[k]
            for k in (
                "product_id",
                "name",
                "category_id",
                "regular_price",
                "price",
                "sale_id",
                "stock",
                "chat_id",
                "repeatable",
            )
        }
        for p, _ in items
    ]
    return dict(
        lines=lines,
        regular=sum(p["regular_price"] for p in lines),
        subtotal=subtotal,
        voucher=v["code"] if v else None,
        discount=discount,
        balance=balance,
        available=available,
        used=used,
        total=subtotal - discount - used,
    )


def quote(uid, mode, confirmation=None, page=0, code=None, use_cash=False):
    if mode not in ("bulk", "listvip"):
        raise ValueError("Mode checkout tidak valid.")
    with db.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        if mode == "listvip":
            session = c.execute(
                """SELECT * FROM district_product_confirmations WHERE token=? AND user_id=?
               AND status='pending' AND created_at>=datetime('now','-30 minutes')""",
                (confirmation, uid),
            ).fetchone()
            if not session:
                raise ValueError("Konfirmasi kedaluwarsa. Pilih produk lagi.")
            cart = {str(session["product_id"]): 1}
        else:
            cart = cart_ids(c, uid)
        data = snapshot(c, uid, cart, code, use_cash)
        if mode == "listvip" and data["subtotal"] != session["quoted_price"]:
            raise ValueError(
                "Harga terbaru " + rupiah(data["subtotal"]) + ". Buka produk dan konfirmasi ulang."
            )
        token = secrets.token_urlsafe(12)
        c.execute("DELETE FROM district_quotes WHERE user_id=? AND mode=? AND consumed=0", (uid, mode))
        c.execute(
            "DELETE FROM district_quotes WHERE rowid IN (SELECT rowid FROM district_quotes WHERE expires<=? LIMIT 50)",
            (int(time.time()),),
        )
        c.execute(
            "INSERT INTO district_quotes VALUES(?,?,?,?,?,?,?,0)",
            (token, uid, mode, confirmation, page, json.dumps(data), int(time.time()) + 900),
        )
        return token, data


def load_quote(c, uid, token):
    r = c.execute(
        """SELECT * FROM district_quotes WHERE token=? AND user_id=? AND consumed=0
                    AND expires>?""",
        (token, uid, int(time.time())),
    ).fetchone()
    if not r:
        raise ValueError("Ringkasan sudah diproses atau kedaluwarsa. Periksa riwayat pesanan.")
    return dict(r), json.loads(r["snapshot"])


def claim(c, uid, token):
    row, data = load_quote(c, uid, token)
    cart = {str(p["product_id"]): 1 for p in data["lines"]}
    if row["mode"] == "bulk" and cart != cart_ids(c, uid):
        raise ValueError("Keranjang berubah. Periksa ulang ringkasan.")
    calculated = calculate(c, uid, cart, data["voucher"])
    current = snapshot(c, uid, cart, data["voucher"], bool(data["used"]), calculated=calculated)
    if current != data:
        raise ValueError(
            "Harga, stok, diskon atau saldo berubah. Total terbaru "
            + rupiah(current["total"])
            + ". Konfirmasi ulang."
        )
    if row["mode"] == "listvip":
        from sin_district import confirm_product_session

        if not confirm_product_session(
            row["confirmation"], uid, "cashback" if data["used"] else "normal", conn=c
        ):
            raise ValueError("Sesi pembelian berakhir.")
    c.execute("UPDATE district_quotes SET consumed=1 WHERE token=?", (token,))
    return calculated, data["used"], row["mode"]
