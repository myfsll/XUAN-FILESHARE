"""V1.3 integration and concurrency tests using real, isolated SQLite files. No network."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telegram.error import Forbidden, RetryAfter, TimedOut
from telegram.ext import ApplicationHandlerStop

import bot
import cashback
import district_admin as admin
import district_alerts as alerts
import district_store as store
import district_ui as ui
import set_txt
import sin_banners as banners
import sin_district as shop
import sin_fileshare_db as db
import sin_hub as hub
import sin_product_admin as products
import sin_runtime
from payment import store as payments
from payment.kipay import KipayError

WHEN = "2020-01-01T07:00 2099-01-01T07:00"


def initialize():
    db.init_db()
    shop.init_db()
    payments.init_payment_db()
    cashback.init_db()
    products.init_db()
    banners.init_db()


def sql(query, *args):
    with db.connection() as conn:
        row = conn.execute(query, args).fetchone()
        return row[0] if row else None


def change(command, raw, reply=None):
    fields = admin.parse(command, raw.split(), reply)
    old = admin.process(command, fields, 777)
    return admin.process(command, fields, 777, expected=old)


def callbacks(keyboard):
    return [b.callback_data for row in keyboard.inline_keyboard for b in row]


class Evolution(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", os.path.join(folder, "store.sqlite")))
        self.enterContext(patch.object(bot, "ADMIN_IDS", {777}))
        self.enterContext(patch.dict(os.environ, {"KIPAY_MODE": "sandbox", "KIPAY_API_KEY": ""}))
        self.enterContext(patch.object(sin_runtime, "_windows", sin_runtime._windows.copy()))
        sin_runtime._windows.clear()
        initialize()
        self.user = NS(id=42, first_name="Ayu 🌟", last_name="", username=None)
        db.register_user(self.user)
        self.msg = NS(
            chat_id=42,
            message_id=8,
            text="menu",
            caption=None,
            photo=None,
            reply_text=AsyncMock(),
            edit_text=AsyncMock(),
            edit_caption=AsyncMock(),
            edit_media=AsyncMock(),
            reply_photo=AsyncMock(return_value=NS(message_id=101)),
            delete=AsyncMock(),
            edit_reply_markup=AsyncMock(),
        )
        self.msg.edit_text.return_value = self.msg
        self.q = NS(
            id="test",
            message=self.msg,
            from_user=self.user,
            data="",
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )
        self.u = NS(
            callback_query=self.q,
            message=self.msg,
            effective_user=self.user,
            effective_message=self.msg,
            effective_chat=NS(id=42, type="private"),
        )
        self.api = NS(
            send_message=AsyncMock(return_value=NS(message_id=9)),
            send_photo=AsyncMock(return_value=NS(message_id=10)),
            get_chat_member=AsyncMock(return_value=NS(status="left")),
            delete_message=AsyncMock(),
        )
        self.ctx = NS(bot=self.api, user_data={}, application=NS(bot=self.api), args=[])

    def add(self, name="VIP", price=20000, stock=-1):
        return shop.add_product(name, "Deskripsi", price, "-1001", stock)

    def pick(self, pid, user=42):
        self.assertTrue(shop.toggle_cart_item(user, "bulk", pid, True)[0])

    def quote(self, pid, user=42, **kw):
        confirm = shop.create_product_confirmation(user, pid, store.product(user, pid)["price"])
        return store.quote(user, "listvip", confirm, **kw)

    def pay(self, order):
        ref = order["order_ref"]
        trx = "SBX-" + ref
        shop.attach_payment(ref, dict(trx_id=trx, amount=order["total"], status="pending"))
        payments.update_payment_status(trx, dict(status="paid", amount=order["total"]))
        shop.mark_paid(ref)
        return ref

    def catalogue(self, **kw):
        return store.catalog(42, "listvip", prefs=dict(store.DEFAULT, **kw))[0]

    async def click(self, key):
        self.u.callback_query = self.q
        self.q.data = key
        self.q.answer.reset_mock()
        if key.startswith("hub:"):
            await hub.callback(self.u, self.ctx)
        else:
            await shop.callback(self.u, self.ctx)
        self.q.answer.assert_awaited_once()

    def page(self):
        call = self.msg.edit_text.await_args
        return call.args[0], callbacks(call.kwargs["reply_markup"])

    def button(self, part):
        return next(k for k in self.page()[1] if part in k)

    def test_page_beyond_fifty_and_size_setting(self):
        self.assertEqual(store.catalog(42, "bulk"), ([], 0, 0, 1))
        with db.connection() as c:
            for i in range(73):
                shop.add_product(f"VIP {i:03}", "", 2000 + i, "-1001", conn=c)
        rows, total, page, pages = store.catalog(42, "bulk", 7)
        self.assertEqual((total, page, pages, len(rows), rows[0]["product_id"]), (73, 7, 10, 8, 57))
        change("shopsize", "12")
        rows, total, page, pages = store.catalog(42, "listvip", 99)
        self.assertEqual((len(rows), page, pages, rows[0]["product_id"]), (1, 6, 7, 73))
        self.assertIn("#73 ", admin.report("storefind", ["VIP", "|", "7"]))
        with self.assertRaises(ValueError):
            change("shopsize", "13")

    def test_category_search_literal_keyword_and_order(self):
        a, b = self.add("Zulu", 10000), self.add("Alpha", 20000)
        cat = change("addcategory", "Koleksi ✨ | Deskripsi | 10")
        change("setcategory", f"{a} {cat}")
        change("storemeta", f"{a} | kÆy % | 30 hari | Syarat | 5 | 1 | 1")
        for term in ("zUl", "kæY", "KOLEK", str(a), "%"):
            self.assertEqual([p["product_id"] for p in self.catalogue(search=term)], [a])
        self.assertFalse(self.catalogue(search="' OR 1=1 --"))
        self.assertEqual(len(self.catalogue(category=cat)), 1)
        for key, first in (("az", b), ("za", a), ("low", a), ("high", b), ("default", b), ("new", b)):
            self.assertEqual(self.catalogue(sort=key)[0]["product_id"], first)
        self.assertEqual(len(self.catalogue(filter="new")), 2)
        change("editcategory", f"{cat} | Baru | Keterangan | 0 | 1")
        self.assertIn("Baru", admin.report("categories", []))
        change("deletecategory", str(cat))
        self.assertFalse(self.catalogue(category=cat))
        self.assertEqual(len(self.catalogue()), 2)
        self.assertEqual(shop.get_product(a)["category_id"], cat)

    def test_inactive_sold_out_hidden_and_persistent_cart(self):
        a, b, c = self.add(), self.add(), self.add(stock=0)
        self.pick(a)
        self.pick(b)
        self.pick(b)
        self.assertFalse(shop.toggle_cart_item(42, "bulk", c)[0])
        self.assertEqual(len(self.catalogue(filter="ready")), 2)
        self.assertEqual(ui.badge(store.product(42, c)), "HABIS")
        sql("UPDATE district_products SET active=0 WHERE product_id=?", a)
        change("storemeta", f"{b} | | | | 0 | 1 | 0")
        store.preference(42, "bulk", filter="ready", sort="low")
        initialize()
        self.assertEqual(store.preference(42, "bulk")["filter"], "ready")
        self.assertEqual(store.preference(42, "listvip"), store.DEFAULT)
        self.assertEqual(store.preference(43, "bulk"), store.DEFAULT)
        self.assertEqual(shop.get_cart_items(42, "bulk"), {str(a): 1, str(b): 1})
        self.assertFalse(shop.get_cart_items(43, "bulk"))
        self.assertFalse(self.catalogue(filter="ready"))
        with self.assertRaises(ValueError):
            store.quote(42, "bulk")
        self.assertIn("tidak tersedia", ui.cart_state(42, None)[2])
        shop.toggle_cart_item(42, "bulk", a, False)
        self.assertEqual(shop.get_cart_items(42, "bulk"), {str(b): 1})

    def test_favorites_independent_and_price_history(self):
        a = self.add()
        for _ in range(2):
            store.select(42, a, "fav", True)
        initialize()
        shop.set_stock(a, 0)
        sql("UPDATE district_products SET price=25000")
        (p,) = self.catalogue(filter="fav")
        self.assertEqual((p["saved_price"], p["price"], p["stock"]), (20000, 25000, 0))
        self.assertIsNone(store.product(43, a)["saved_price"])
        self.assertFalse(shop.list_user_orders(42))
        self.assertFalse(shop.get_cart_items(42, "bulk"))
        store.select(42, a, "fav", False)
        self.assertFalse(self.catalogue(filter="fav"))

    def test_sale_windows_overlap_per_user_ending_and_stack(self):
        pid = self.add()
        sid = change("flashsale", f"{pid} 14000 {WHEN} 5 1 0")
        with self.assertRaises(ValueError):
            change("flashsale", f"{pid} 13500 {WHEN} 5 1 0")
        for stamp, price in (
            ("2019-12-31 23:59:59", 20000),
            ("2020-01-01 00:00:00", 14000),
            ("2099-01-01 00:00:00", 20000),
        ):
            with patch.object(store, "utc", return_value=stamp):
                self.assertEqual(store.product(42, pid)["price"], price)
        self.assertEqual(self.catalogue(filter="promo")[0]["sale_id"], sid)
        shop.create_voucher("OLD", "fixed", 2000)
        with self.assertRaises(ValueError):
            self.quote(pid, code="OLD")
        change("editflash", f"{sid} 12000 {WHEN} 5 1 1")
        ref = self.pay(shop.create_order(42, {pid: 1}, "OLD"))
        self.assertEqual(store.product(42, pid)["price"], 20000)
        self.assertEqual(store.product(43, pid)["price"], 12000)
        self.assertIn("Lunas 1", admin.report("flashstats", [str(sid)]))
        change("endflash", str(sid))
        self.assertEqual(store.product(43, pid)["price"], 20000)
        self.assertEqual(shop.get_order(ref)["items"][0]["unit_price"], 12000)
        self.assertEqual(shop.get_product(pid)["price"], 20000)

    def test_voucher_dates_product_scope_first_purchase_and_legacy(self):
        pid = self.add()
        other = self.add()
        change(
            "district_voucher",
            f"SIN fixed 25000 5000 pid={pid} start=2020-01-01T07:00 end=2099-01-01T07:00 first=1",
        )
        with self.assertRaises(ValueError):
            self.quote(other, code="SIN")
        with (
            patch.object(store, "utc", return_value="2099-01-01 00:00:00"),
            self.assertRaises(ValueError),
        ):
            self.quote(pid, code="SIN")
        self.pick(pid)
        self.pick(other)
        self.assertEqual(store.quote(42, "bulk", code="sin")[1]["discount"], 20000)
        change("editvoucher", "SIN cap=500 user=1")
        self.pay(shop.create_order(42, {other: 1}))
        with self.assertRaisesRegex(ValueError, "pertama"):
            self.quote(pid, code="SIN")
        change("editvoucher", "SIN first=0")
        self.assertEqual(self.quote(pid, code="SIN")[1]["discount"], 500)
        ref = self.pay(shop.create_order(42, {pid: 1}, "sin"))
        shop.mark_paid(ref)
        self.assertIn("Lunas 1", admin.report("voucherstats", ["SIN"]))
        with self.assertRaisesRegex(ValueError, "Kuota"):
            self.quote(pid, code="SIN")
        change("offvoucher", "SIN")
        with self.assertRaisesRegex(ValueError, "aktif"):
            self.quote(pid, 43, code="SIN")
        shop.create_voucher("LEGACY", "percent", 10, 10000, 2)
        self.assertEqual(self.quote(other, code="LEGACY")[1]["discount"], 2000)

    def test_total_single_snapshot_reservation_and_release(self):
        a, b = self.add(stock=2), self.add("Silver", 10000)
        cat = change("addcategory", "Pilihan")
        change("setcategory", f"{a} {cat}")
        change("flashsale", f"{a} 15000 {WHEN} 1 1 1")
        change("district_voucher", f"VIP percent 20 12000 cap=2500 cat={cat} max=1 user=1")
        cashback.configure("enabled", "ON")
        cashback.manual_change(777, 42, 5000, "ADMIN_ADD", "Uji")
        self.pick(a)
        self.pick(b)
        self.assertEqual(store.quote(42, "bulk", code="VIP")[1]["used"], 0)
        token, d = store.quote(42, "bulk", code="VIP", use_cash=True)
        self.assertEqual(
            (d["regular"], d["subtotal"], d["discount"], d["used"], d["total"]),
            (30000, 25000, 2500, 5000, 17500),
        )
        order = shop.create_order(42, {}, checkout_token=token)
        ref = order["order_ref"]
        self.assertEqual(order["total"], 17500)
        self.assertEqual(cashback.balance(42), 5000)
        self.assertEqual(self.quote(b, use_cash=True)[1]["used"], 0)
        self.assertEqual(store.product(43, a)["price"], 20000)
        self.assertEqual(shop.get_order(ref)["items"][0]["regular_price"], 20000)
        shop.attach_payment(ref, dict(trx_id="SBX-held", amount=17500, status="pending"))
        shop.cancel_order(ref, 42)
        self.assertIn("Ditahan 1", admin.report("voucherstats", ["VIP"]))
        shop.mark_expired(ref)
        self.assertEqual(shop.get_product(a)["stock"], 2)
        self.assertEqual(store.quote(42, "bulk", code="VIP", use_cash=True)[1]["total"], 17500)
        self.assertIn("Sisa 1", admin.report("flashstats", []))

    async def concurrent(self, *attempts):
        return await asyncio.gather(
            *(
                asyncio.to_thread(shop.create_order, uid, {}, checkout_token=tok)
                for uid, tok in attempts
            ),
            return_exceptions=True,
        )

    async def test_same_token_concurrent_and_restart(self):
        pid = self.add(stock=2)
        token, _ = self.quote(pid)
        with self.assertRaises(ValueError):
            shop.create_order(43, {}, checkout_token=token)
        initialize()
        orders = await self.concurrent((42, token), (42, token))
        self.assertEqual({o["reused"] for o in orders}, {True, False})
        self.assertEqual(len({o["order_ref"] for o in orders}), 1)
        self.assertEqual(shop.get_product(pid)["stock"], 1)
        self.assertTrue(shop.create_order(42, {}, checkout_token=token)["reused"])

    async def test_parallel_voucher_last_slot_then_failed_invoice(self):
        pid = self.add()
        change("district_voucher", "ONCE percent 10 max=1")
        attempts = [(u, self.quote(pid, u, code="ONCE")[0]) for u in (42, 43)]
        results = await self.concurrent(*attempts)
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1)
        winner = next(r for r in results if isinstance(r, dict))
        shop.mark_payment_failed(winner["order_ref"])
        self.assertEqual(self.quote(pid, 44, code="ONCE")[1]["total"], 18000)

    async def test_parallel_promo_last_slot_never_charges_regular_price(self):
        pid = self.add()
        change("flashsale", f"{pid} 15000 {WHEN} 1 0 1")
        results = await self.concurrent(*[(u, self.quote(pid, u)[0]) for u in (42, 43)])
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1)
        self.assertEqual([r["total"] for r in results if isinstance(r, dict)], [15000])
        self.assertIn("Sisa 0", admin.report("flashstats", []))

    async def test_parallel_cashback_two_modes(self):
        pid = self.add()
        self.pick(pid)
        cashback.configure("enabled", "ON")
        cashback.manual_change(777, 42, 3000, "ADMIN_ADD", "Uji")
        first = self.quote(pid, use_cash=True)[0]
        second = store.quote(42, "bulk", use_cash=True)[0]
        results = await self.concurrent((42, first), (42, second))
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1)
        self.assertEqual(
            sql("SELECT sum(amount) FROM cashback_reservations WHERE state='RESERVED'"), 3000
        )

    def test_reprice_stock_and_session_timeouts_fail_closed(self):
        a, b = self.add(stock=3), self.add()
        conf = shop.create_product_confirmation(42, a, 19900)
        with self.assertRaisesRegex(ValueError, "Harga terbaru"):
            store.quote(42, "listvip", conf)
        token, _ = self.quote(a)
        sql("UPDATE district_products SET price=21000 WHERE product_id=?", a)
        with self.assertRaisesRegex(ValueError, "Konfirmasi ulang"):
            shop.create_order(42, {}, checkout_token=token)
        token, _ = self.quote(a)
        shop.set_stock(a, 2)
        with self.assertRaisesRegex(ValueError, "stok"):
            shop.create_order(42, {}, checkout_token=token)
        token, _ = self.quote(a)
        sql("UPDATE district_product_confirmations SET created_at='2001-01-01'")
        with self.assertRaisesRegex(ValueError, "berakhir"):
            shop.create_order(42, {}, checkout_token=token)
        self.pick(a)
        token, _ = store.quote(42, "bulk")
        self.pick(b)
        with self.assertRaisesRegex(ValueError, "Keranjang"):
            shop.create_order(42, {}, checkout_token=token)
        token, _ = store.quote(42, "bulk")
        sql("UPDATE district_quotes SET expires=0")
        with self.assertRaisesRegex(ValueError, "kedaluwarsa"):
            shop.create_order(42, {}, checkout_token=token)
        self.assertFalse(shop.list_user_orders(42))

    def test_kipay_limits_and_wrong_invoice(self):
        for price in (999, 100_000_001):
            token, _ = self.quote(self.add(price=price))
            with self.assertRaises(KipayError):
                shop.create_order(42, {}, checkout_token=token)
        order = shop.create_order(42, {self.add(): 1})
        ref = order["order_ref"]
        for bad in (
            dict(amount=20001),
            dict(amount=20000.0),
            dict(amount=20000, note="wrong"),
            dict(amount=19999),
            dict(amount=20000, requested_amount=1000),
        ):
            with self.assertRaises(ValueError):
                shop.attach_payment(ref, dict(bad, trx_id="SBX-invalid", status="pending"))
        self.assertIsNone(payments.get_payment_by_ref(ref))
        self.assertEqual(shop.get_order(ref)["status"], "creating_payment")

    def test_verified_bestsellers_and_recommendations(self):
        a, b, c, d, e = [self.add(str(i)) for i in range(5)]
        self.pay(shop.create_order(42, {a: 1}))
        ref = self.pay(shop.create_order(43, {b: 1}))
        shop.mark_paid(ref)
        sql("UPDATE district_orders SET paid_at=datetime('now','-10 days') WHERE order_ref=?", ref)
        shop.create_order(44, {c: 1})
        failed = shop.create_order(45, {d: 1})
        shop.mark_payment_failed(failed["order_ref"])
        self.assertEqual([r["product_id"] for r in self.catalogue(filter="best", period="today")], [a])
        for period, n in (("7", 1), ("30", 2), ("all", 2)):
            self.assertEqual(len(self.catalogue(filter="best", period=period)), n)
        self.assertEqual(store.product(42, b)["sales"], 1)
        self.assertIn("Terjual 1", admin.report("productstats", [str(b)]))
        change("storemeta", f"{a} | | | | 0 | 0 | 1")
        with self.assertRaisesRegex(ValueError, "dibeli"):
            self.quote(a)
        shop.set_stock(d, 0)
        sql("UPDATE district_products SET active=0 WHERE product_id=?", e)
        for _ in range(5):
            self.add()
        recs = store.catalog(42, "listvip", related=store.product(42, c))[0]
        self.assertEqual(len(recs), 3)
        self.assertTrue({a, c, d, e}.isdisjoint(p["product_id"] for p in recs))
        self.assertEqual(recs[0]["product_id"], b)
        sql("UPDATE payment_orders SET status='failed'")
        self.assertFalse(self.catalogue(filter="best"))

    async def test_search_navigation_timeout_cancel_and_media_isolation(self):
        for i in range(10):
            self.add(f"Gold {i}")
        await self.click("hub:s:bulk:search")
        self.msg.text = None
        self.u.callback_query = None
        await sin_runtime.guard(self.u, self.ctx)
        self.assertIn("store_input", self.ctx.user_data)
        self.msg.text = "gOLD"
        with self.assertRaises(ApplicationHandlerStop):
            await sin_runtime.guard(self.u, self.ctx)
        self.assertEqual(store.preference(42, "bulk")["search"], "gOLD")
        self.assertEqual(store.preference(42, "listvip")["search"], "")
        await self.click("hub:bulk:1")
        await self.click("hub:pick:1:10:1")
        self.assertIn("1 produk", self.page()[0])
        await self.click("hub:s:bulk:cart:0")
        self.assertIn("Gold 9", self.page()[0])
        await self.click(self.button(":detail:"))
        self.assertIn("hub:bulk:1", self.page()[1])
        await self.click("hub:bulk:1")
        await self.click(self.button(":reset"))
        self.assertEqual(store.preference(42, "bulk"), store.DEFAULT)
        await self.click("hub:s:bulk:search")
        await self.click("hub:bulk:0")
        self.assertNotIn("store_input", self.ctx.user_data)
        self.ctx.user_data["store_input"] = (42, 0, "search", "listvip", None)
        self.u.callback_query = None
        self.msg.text = "Gold 1"
        with self.assertRaises(ApplicationHandlerStop):
            await sin_runtime.guard(self.u, self.ctx)
        self.assertEqual(store.preference(42, "listvip"), store.DEFAULT)
        for field in (
            "set_txt_pending",
            "sin_batch_upload",
            "share_input",
            "product_admin_pending_change",
        ):
            self.ctx.user_data[field] = True
            await self.click("hub:s:listvip:search")
            self.assertNotIn("store_input", self.ctx.user_data)
            self.ctx.user_data.pop(field)

    async def test_navigation_one_row_per_product_no_fileshare_or_quantity(self):
        for i in range(9):
            self.add(f"Pilihan {i}")
        change("addcategory", "Koleksi")
        change("setcategory", "1 1")
        self.pick(2)
        await self.click("hub:s:listvip:cats:0")
        await self.click("hub:s:listvip:cat:1")
        self.assertIn("Koleksi", self.page()[0])
        await self.click("hub:s:listvip:reset")
        await self.click("hub:s:listvip:filters")
        await self.click(self.button(":sort:high"))
        await self.click("hub:listvip:1")
        await self.click("hub:item:1:9")
        await self.click(self.button(":star:"))
        await self.click(self.button(":buy:"))
        self.assertIn("Rp20.000", self.page()[0])
        await self.click(self.button(":leave:"))
        await self.click(self.button("hub:cancel"))
        self.assertIn("hub:item:1:9", self.page()[1])
        await self.click("hub:profile")
        await self.click(self.button(":fav"))
        self.assertIn("hub:item:0:9", self.page()[1])
        self.assertEqual(shop.get_cart_items(42, "bulk"), {"2": 1})
        self.assertFalse(shop.list_user_orders(42))
        for key in (
            "hub:bulk:0",
            "hub:s:bulk:cart:0",
            "bulk:checkout",
            "hub:files",
            "hub:upload",
            "hub:batch",
            "hub:guide",
        ):
            await self.click(key)
        self.assertEqual(list(map(len, hub.keyboard().inline_keyboard)), [2, 2, 1])
        for call in self.msg.edit_text.await_args_list:
            markup = call.kwargs.get("reply_markup")
            if not markup:
                continue
            for row in markup.inline_keyboard:
                self.assertLessEqual(len(row), 2)
                for b in row:
                    self.assertNotRegex(
                        b.text.upper(),
                        r"FILE ?SHARE|MY FILES|FILE MANAGER|UPLOAD FILE|BATCH FILE|DOWNLOAD CENTER",
                    )
                    self.assertLessEqual(len(b.callback_data.encode()), 64)
                    if b.callback_data.startswith(("hub:item:", "hub:pick:", "bulk:checkout")):
                        self.assertEqual(len(row), 1)

    async def test_enter_voucher_toggle_cashback_no_invoice_until_agreement(self):
        self.add()
        cashback.configure("enabled", "ON")
        cashback.manual_change(777, 42, 4000, "ADMIN_ADD", "Uji")
        shop.create_voucher("SAVE", "fixed", 2000)
        await self.click("hub:item:0:1")
        await self.click(self.button(":buy:"))
        await self.click(self.button(":voucher:"))
        self.u.callback_query = None
        self.msg.text = "save"
        with self.assertRaises(ApplicationHandlerStop):
            await sin_runtime.guard(self.u, self.ctx)
        sent = self.api.send_message.await_args.kwargs
        self.assertIn("Rp18.000", sent["text"])
        cash = next(k for k in callbacks(sent["reply_markup"]) if ":cash:" in k)
        await self.click(cash)
        self.assertIn("Total bayar · Rp14.000", self.page()[0])
        await self.click(self.button(":drop:"))
        self.assertIn("Total bayar · Rp16.000", self.page()[0])
        await self.click(self.button(":cancel:"))
        self.assertFalse(shop.list_user_orders(42))
        self.assertEqual(cashback.balance(42), 4000)

    async def test_changed_amount_reconfirm_restart_owner_and_duplicate(self):
        self.add()
        self.pick(self.add("Bulk"))
        gateway = NS(
            create_transaction=AsyncMock(
                return_value=dict(
                    mode="sandbox",
                    status="pending",
                    amount=20123,
                    fee_amount=100,
                    fee_bearer="customer",
                    unique_code=23,
                    trx_id="SBX-amount",
                )
            ),
            get_transaction=AsyncMock(),
            get_qr_png=AsyncMock(return_value=b"QR"),
        )
        with patch.object(shop, "get_gateway", return_value=gateway):
            await self.click("hub:item:0:1")
            await self.click(self.button(":buy:"))
            gateway.create_transaction.assert_not_awaited()
            await self.click(self.button(":pay:"))
            self.assertIn("Total akhir · Rp20.123", self.page()[0])
            self.msg.reply_photo.assert_not_awaited()
            accept = self.button(":accept:")
            ref = shop.list_user_orders(42)[0]["order_ref"]
            gateway.get_transaction.return_value = dict(
                status="pending", amount=20123, trx_id="SBX-amount", note=ref
            )
            token = accept.split(":")[-1]
            self.assertFalse(shop._claim_qr(99, ref, token, "listvip"))
            self.ctx.user_data.clear()
            initialize()
            await self.click(f"district:track:{ref}")
            self.assertIn(accept, self.page()[1])
            await self.click(accept)
            await self.click(accept)
            self.msg.reply_photo.assert_awaited_once()
            gateway.create_transaction.assert_awaited_once_with(20000, ref)
            self.assertEqual(payments.get_payment_by_ref(ref)["amount"], 20123)
            await self.click("district:cancel:" + ref)
        self.assertEqual(shop.get_cart_items(42, "bulk"), {"2": 1})

    async def test_invalid_invoice_releases_stock_no_qr(self):
        self.pick(self.add(stock=1))
        gateway = NS(
            create_transaction=AsyncMock(
                return_value=dict(mode="sandbox", status="pending", amount=30000, trx_id="SBX-wrong")
            ),
            get_qr_png=AsyncMock(),
        )
        with patch.object(shop, "get_gateway", return_value=gateway):
            await self.click("bulk:checkout")
            await self.click(self.button(":pay:"))
        gateway.get_qr_png.assert_not_awaited()
        self.assertEqual(shop.list_user_orders(42)[0]["status"], "payment_failed")
        self.assertEqual(shop.get_product(1)["stock"], 1)
        self.assertEqual(shop.get_cart_items(42, "bulk"), {"1": 1})

    async def test_membership_blocks_nonrepeatable_before_gateway(self):
        self.add()
        change("storemeta", "1 | gold | 1 tahun | | 0 | 0 | 1")
        self.api.get_chat_member.return_value = NS(status="member")
        await self.click("hub:item:0:1")
        await self.click(self.button(":buy:"))
        with patch.object(shop, "get_gateway") as gateway:
            await self.click(self.button(":pay:"))
            gateway.assert_not_called()
        self.assertFalse(shop.list_user_orders(42))

    async def test_alert_opt_in_current_price_retry_blocked_and_unsubscribe(self):
        a = self.add(stock=0)
        await self.click("hub:item:0:1")
        await self.click(self.button(":watch:"))
        await self.click(self.button(":watch:"))
        self.assertEqual(sql("SELECT count(*) FROM district_alerts"), 0)
        store.select(42, a, "watch", True)
        store.select(42, a, "watch", True)
        store.select(43, a, "watch", True)
        self.assertEqual(await alerts.notify_one(self.api), 15)
        initialize()
        shop.set_stock(a, 3)
        change("flashsale", f"{a} 17000 {WHEN} 0 0 1")
        self.api.send_message.side_effect = [RetryAfter(4), Forbidden("blocked"), NS(message_id=20)]
        self.assertGreaterEqual(await alerts.notify_one(self.api), 5)
        self.assertEqual(sql("SELECT state FROM district_alerts WHERE user_id=42"), "pending")
        await alerts.notify_one(self.api)
        self.assertEqual(sql("SELECT state FROM district_alerts WHERE user_id=43"), "failed")
        sql("UPDATE district_alerts SET due=0")
        await alerts.notify_one(self.api)
        await alerts.notify_one(self.api)
        sent = self.api.send_message.await_args.kwargs
        self.assertEqual(sent["chat_id"], 42)
        self.assertIn("Rp17.000", sent["text"])
        self.assertIn("hub:item:0:1", callbacks(sent["reply_markup"]))
        self.assertEqual(self.api.send_message.await_count, 3)
        self.assertEqual(sql("SELECT state FROM district_alerts WHERE user_id=42"), "sent")

    async def test_uncertain_alert_never_resent(self):
        pid = self.add(stock=0)
        for uid in (42, 43):
            store.select(uid, pid, "watch", True)
        shop.set_stock(pid, 1)
        self.api.send_message.side_effect = TimedOut()
        await alerts.notify_one(self.api)
        self.assertIsNotNone(alerts.take(9999999999))
        alerts.recover()
        self.assertEqual(sql("SELECT count(*) FROM district_alerts WHERE state='unknown'"), 2)
        await alerts.notify_one(self.api)
        self.api.send_message.assert_awaited_once()

    async def test_admin_preview_identity_private_cancel_replay_audit(self):
        self.ctx.args = ["Rahasia"]
        self.msg.text = "/addcategory Rahasia"
        await admin.command(self.u, self.ctx)
        self.assertNotIn("store_change", self.ctx.user_data)
        with patch.object(bot, "ADMIN_IDS", {42}):
            self.u.effective_chat.type = "group"
            await admin.command(self.u, self.ctx)
            self.assertNotIn("store_change", self.ctx.user_data)
            self.u.effective_chat.type = "private"
            await admin.command(self.u, self.ctx)
            self.assertEqual(sql("SELECT count(*) FROM district_categories"), 0)
            token = self.ctx.user_data["store_change"][0]
            self.q.data = "shopadmin:n:" + token
            await admin.confirm(self.u, self.ctx)
            self.assertEqual(sql("SELECT count(*) FROM district_categories"), 0)
            await admin.command(self.u, self.ctx)
            self.q.data = "shopadmin:y:" + self.ctx.user_data["store_change"][0]
            self.msg.chat_id = 81
            await admin.confirm(self.u, self.ctx)
            self.msg.chat_id = 42
            with patch.object(bot, "ADMIN_IDS", set()):
                await admin.confirm(self.u, self.ctx)
            self.assertEqual(sql("SELECT count(*) FROM district_categories"), 0)
            await admin.confirm(self.u, self.ctx)
            await admin.confirm(self.u, self.ctx)
        self.assertEqual(sql("SELECT count(*) FROM district_categories"), 1)
        self.assertEqual(sql("SELECT count(*) FROM district_product_audit WHERE admin_id=42"), 1)

    def test_stale_admin_preview_rollback_and_guard_invalid_settings(self):
        pid = self.add()
        fields = admin.parse("district_stock", [str(pid), "3"])
        before = admin.process("district_stock", fields, 777)
        shop.set_stock(pid, 5)
        with self.assertRaisesRegex(ValueError, "berubah"):
            admin.process("district_stock", fields, 777, expected=before)
        self.assertEqual(shop.get_product(pid)["stock"], 5)
        for cmd, args in (
            ("editcategory", "1 | satu | 1"),
            ("district_voucher", "CODE percent 120"),
            ("flashsale", f"{pid} 21000 {WHEN} 1 1 0"),
            ("setcategory", f"{pid} 0 7"),
        ):
            with self.assertRaises(ValueError):
                change(cmd, args)

    async def test_native_store_pagination_button_and_utf16_message_caption(self):
        for i in range(9):
            self.add(f"Vip {i}")
        emoji = "5368324170671202286"
        payload = {
            "blocks": [
                dict(
                    type="paragraph",
                    text="{FIRST_NAME}👍",
                    entities=[dict(type="custom_emoji", custom_emoji_id=emoji, offset=12, length=2)],
                ),
                dict(
                    type="photo",
                    file_id="owner",
                    caption="{FIRST_NAME}👑",
                    caption_entities=[dict(type="bold", offset=12, length=2)],
                ),
            ]
        }
        set_txt.set_native_rich_message("listvip", payload)
        banners.save_banner("listvip", "custom", 777)
        initialize()
        with patch.object(
            set_txt, "send_native_rich_message", new=AsyncMock(return_value={"message_id": 106})
        ) as native:
            for key in ("district:listvip", "hub:listvip:1", "hub:listvip:0"):
                await self.click(key)
                call = native.await_args
                blocks = call.args[2]["blocks"]
                self.assertEqual(blocks[0]["entities"][0]["custom_emoji_id"], emoji)
                self.assertEqual(blocks[0]["entities"][0]["offset"], 6)
                self.assertEqual(blocks[1]["caption_entities"][0]["offset"], 6)
                self.assertEqual(blocks[1]["file_id"], "owner")
                self.assertTrue(callbacks(call.kwargs["reply_markup"])[0].startswith("hub:item:"))
                self.assertIn("Halaman", str(blocks[2]))
            self.assertEqual(native.await_count, 3)
            self.assertEqual(self.api.send_photo.await_args.kwargs["photo"], "custom")
            self.api.send_message.assert_not_awaited()
        self.assertEqual(set_txt.get_native_rich_message("listvip"), payload)

    async def test_rich_category_product_banner_sample_and_html_escaping(self):
        pid = self.add("<Gold> 🎉")
        change("addcategory", "VIP")
        change("setcategory", f"{pid} 1")
        reply = NS(
            text=None,
            caption="👑 {PRODUCT_NAME}",
            entities=[],
            caption_entities=[
                dict(type="custom_emoji", offset=0, length=2, custom_emoji_id="5368324170671202286"),
                dict(type="bold", offset=3, length=14),
            ],
        )
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI": "1"}):
            change("storetext", "detail 1", reply)
        change("storebanner", "detail 1", NS(photo=[NS(file_id="banner")]))
        article = {"blocks": [{"type": "paragraph", "text": {"type": "bold", "text": "Kelas VIP"}}]}
        change("storetext", "category 1", NS(rich_message=article))
        banners.save_banner("product", "sample", 777, pid)
        initialize()
        with patch.object(set_txt, "send_native_rich_message", new=AsyncMock()) as native:
            await self.click("hub:s:listvip:cat:1")
            self.assertEqual(native.await_args.args[2]["blocks"][0], article["blocks"][0])
        await self.click("hub:item:0:1")
        media = self.msg.edit_media.await_args.kwargs["media"]
        self.assertEqual(media.media, "banner")
        self.assertIn("<b>&lt;Gold&gt; 🎉</b>", media.caption)
        self.assertIn('emoji-id="5368324170671202286"', media.caption)
        self.assertEqual(
            json.loads(sql("SELECT entities FROM district_content WHERE target='detail:1'"))[0][
                "length"
            ],
            2,
        )
        await self.click("hub:s:listvip:sample:0:1")
        self.assertEqual(self.msg.edit_media.await_args.kwargs["media"].media, "sample")
        self.assertFalse(shop.list_user_orders(42))

    def test_migrate_v12_copy_twice_preserve_pending_data_templates_wallet(self):
        src = db.DB_PATH + ".legacy"
        with patch.object(db, "DB_PATH", src), patch.object(store, "migrate"):
            initialize()
            self.add("Lama", 23000, 6)
            shop.create_voucher("OLD", "fixed", 500)
            cashback.manual_change(777, 42, 11000, "ADMIN_ADD", "Saldo awal")
            db.register_user(self.user)
            sql(
                "INSERT INTO district_orders(order_ref,user_id,subtotal,total,status,payment_trx_id) VALUES('SD-legacy',42,23000,23000,'awaiting_payment','SBX-legacy')"
            )
            sql(
                "INSERT INTO district_order_items(order_ref,product_id,product_name,unit_price,quantity,chat_id) VALUES('SD-legacy',1,'Lama',23000,1,'-1001')"
            )
            payments.create_payment_order(
                "SD-legacy", 42, 23000, dict(trx_id="SBX-legacy", amount=23000)
            )
            sql("INSERT INTO district_cart_items(user_id,product_id,mode) VALUES(42,1,'bulk')")
            sql("INSERT INTO shared_files(code,file_id,file_type) VALUES('lama','asset','document')")
            payload = {"blocks": [{"type": "paragraph", "text": "Halo {NAME}"}]}
            set_txt.set_native_rich_message("listvip", payload)
            banners.save_banner("listvip", "lama-banner", 777)
            backup = db.backup_before_upgrade(13)
            self.assertIn("pre-v13-", Path(backup).name)
        target = src + ".copy"
        shutil.copyfile(backup, target)
        with patch.object(db, "DB_PATH", target):
            initialize()
            initialize()
            self.assertIsNone(db.backup_before_upgrade(13))
            self.assertEqual(sql("PRAGMA integrity_check"), "ok")
            self.assertIsNone(sql("PRAGMA foreign_key_check"))
            self.assertEqual(cashback.balance(42), 11000)
            self.assertEqual(shop.get_product(1)["price"], 23000)
            self.assertEqual(shop.get_cart_items(42, "bulk"), {"1": 1})
            self.assertEqual(store.quote(42, "bulk", code="OLD")[1]["total"], 22500)
            self.assertEqual(payments.get_payment_by_ref("SD-legacy")["amount"], 23000)
            self.assertEqual(shop.get_order("SD-legacy")["items"][0]["unit_price"], 23000)
            self.assertEqual(sql("SELECT file_id FROM shared_files WHERE code='lama'"), "asset")
            self.assertEqual(set_txt.get_native_rich_message("listvip"), payload)
            self.assertEqual(banners.get_banner("listvip"), "lama-banner")
            self.assertEqual(db.get_user(42)["first_name"], self.user.first_name)
        for original in (src, backup):
            with patch.object(db, "DB_PATH", original):
                self.assertIsNone(sql("SELECT name FROM sqlite_master WHERE name='district_quotes'"))

    async def test_signed_duplicate_webhook_settles_promotions_wallet_and_native_delivery_once(self):
        from payment import webhook
        from test_kipay_webhook_validation import FakeWebhookRequest

        self.enterContext(patch.dict(os.environ, {"KIPAY_WEBHOOK_SECRET": "test-secret"}))
        self.enterContext(patch.object(webhook, "_application", self.ctx.application))
        self.enterContext(patch("payment.testimonials.publish_testimonial", new=AsyncMock()))
        self.api.create_chat_invite_link = AsyncMock(return_value=NS(invite_link="https://t.me/+access"))
        pid = self.add("Silver", 20000, 1)
        change("flashsale", f"{pid} 15000 {WHEN} 1 1 1")
        shop.create_voucher("FIX", "fixed", 1000, max_uses=1)
        cashback.configure("enabled", "ON")
        cashback.configure("rate", "10")
        cashback.manual_change(777, 42, 4000, "ADMIN_ADD", "Uji")
        token, _ = self.quote(pid, code="FIX", use_cash=True)
        order = shop.create_order(42, {}, checkout_token=token)
        self.assertEqual(order["total"], 10000)
        ref = order["order_ref"]
        shop.attach_payment(ref, dict(trx_id="SBX-v13", amount=10000))
        current = dict(trx_id="SBX-v13", amount=10000, note=ref, status="paid")
        self.enterContext(
            patch.object(
                webhook, "get_gateway", return_value=NS(get_transaction=AsyncMock(return_value=current))
            )
        )
        request = FakeWebhookRequest(dict(event="transaction.paid", transaction=dict(trx_id="SBX-v13")))
        native = {"blocks": [dict(type="paragraph", text={"type": "bold", "text": "{PRODUCT_NAME}"})]}
        set_txt.set_native_rich_message("paid", native)
        with patch.object(
            set_txt, "send_native_rich_message", new=AsyncMock(return_value={"message_id": 55})
        ) as send:
            await webhook.webhook_handler(request)
            initialize()
            await webhook.webhook_handler(request)
            send.assert_awaited_once()
            blocks = send.await_args.args[2]["blocks"]
            self.assertEqual(blocks[0]["text"], dict(type="bold", text="Silver"))
            self.assertIn("https://t.me/+access", str(blocks[1]))
            self.assertIn("'code'", str(blocks[1]))
        self.api.create_chat_invite_link.assert_awaited_once()
        self.assertEqual(cashback.balance(42), 1000)
        self.assertEqual(sql("SELECT used_count FROM district_vouchers WHERE code='FIX'"), 1)
        self.assertEqual(shop.get_order(ref)["status"], "completed")
        self.assertEqual(store.product(42, pid)["sales"], 1)

    async def test_large_delivery_resume_only_unsent_units_and_preserve_receipt(self):
        from telegram.error import BadRequest

        with db.connection() as conn:
            ids = [shop.add_product(f"Produk {i}", "", 15000, "-1001", conn=conn) for i in range(55)]
        order = shop.create_order(42, {pid: 1 for pid in ids})
        ref = self.pay(order)
        self.api.create_chat_invite_link = AsyncMock(
            side_effect=[NS(invite_link=f"https://t.me/+uji{i:03}") for i in ids]
        )
        self.api.send_message.side_effect = [NS(message_id=1), BadRequest("rejected"), NS(message_id=2)]
        with (
            patch.object(shop, "_notify_admins", new=AsyncMock()),
            patch.object(asyncio, "sleep", new=AsyncMock()),
        ):
            await shop.deliver_paid_order(self.ctx.application, ref)
            self.assertEqual(shop.get_order(ref)["delivered_units"], 20)
            self.assertEqual(shop.get_order(ref)["status"], "delivery_failed")
            initialize()
            self.api.send_message.reset_mock()
            self.api.send_message.side_effect = None
            await shop.deliver_paid_order(self.ctx.application, ref)
        self.assertEqual(self.api.create_chat_invite_link.await_count, 55)
        self.assertEqual(shop.get_order(ref)["delivered_units"], 55)
        self.assertEqual(shop.get_order(ref)["status"], "completed")
        self.assertEqual(self.api.send_message.await_count, 2)
        resumed = "\n".join(call.args[1] for call in self.api.send_message.await_args_list)
        self.assertNotIn("uji020", resumed)
        self.assertIn("uji021", resumed)
        self.assertIn("uji055", resumed)
        set_txt.set_text("order", "<u>{ORDER_ID}</u>")
        await self.click("district:track:" + ref)
        await self.click(self.button(":part:"))
        self.assertIn("<u>" + ref + "</u>", self.page()[0])
        self.assertIn("Halaman 2/7", self.page()[0])
        self.assertIn("Produk 8 ", self.page()[0])

    async def test_native_checkout_custom_icon_and_admin_help_commands(self):
        import premium_emoji
        import admin_help_center
        from telegram.ext import Application

        with (
            patch.object(sin_runtime, "configure_logging"),
            patch.object(bot, "BOT_TOKEN", "123456:offline"),
            patch.object(Application, "run_polling", autospec=True) as run,
        ):
            bot.main()
        app = run.call_args.args[0]
        self.assertTrue(set(admin.GUIDE) <= admin_help_center._registered_commands(app))
        self.assertIn("store", admin_help_center._available_categories(app))
        self.add("Gold 🌟")
        self.pick(1)
        article = {"blocks": [dict(type="paragraph", text="{PRICE}")]}
        set_txt.set_native_rich_message("checkout", article)
        with (
            patch.object(premium_emoji, "ENABLE_PREMIUM_BUTTON_ICONS", True),
            patch.object(
                set_txt, "send_native_rich_message", new=AsyncMock(return_value={"message_id": 2})
            ) as send,
        ):
            await self.click("bulk:checkout")
            msg = send.await_args.args[2]["blocks"]
            self.assertEqual(msg[0]["text"], "Rp20.000")
            self.assertIn("'bold'", str(msg[1]))
            buttons = send.await_args.kwargs["reply_markup"].inline_keyboard
            pay = next(b for row in buttons for b in row if ":pay:" in b.callback_data)
            self.assertEqual(pay.style, "success")
            self.assertIn(pay.icon_custom_emoji_id, premium_emoji.PREMIUM_EMOJI.values())
            self.assertEqual(set_txt.get_native_rich_message("checkout"), article)
        self.assertFalse(shop.list_user_orders(42))

    async def test_reused_gateway_reference_does_not_overwrite_invoice(self):
        existing = self.add()
        first = shop.create_order(43, {existing: 1})
        shop.attach_payment(first["order_ref"], dict(trx_id="SBX-reused", amount=20000))
        pid = self.add(stock=1)
        self.pick(pid)
        gateway = NS(
            create_transaction=AsyncMock(
                return_value=dict(mode="sandbox", status="pending", amount=20000, trx_id="SBX-reused")
            ),
            get_qr_png=AsyncMock(),
        )
        with patch.object(shop, "get_gateway", return_value=gateway):
            await self.click("bulk:checkout")
            await self.click(self.button(":pay:"))
        self.assertEqual(payments.get_payment_by_trx("SBX-reused")["user_id"], 43)
        self.assertEqual(shop.get_product(pid)["stock"], 1)
        self.assertEqual(shop.list_user_orders(42)[0]["status"], "payment_failed")
        gateway.get_qr_png.assert_not_awaited()

    async def test_search_does_not_consume_support_report_or_replace_filter(self):
        import sin_support

        self.enterContext(patch.object(sin_support, "_drafts", sin_support.OrderedDict()))
        draft = sin_support.begin(self.u, "bug")
        for key in ("hub:s:listvip:search", "hub:s:bulk:voucher"):
            self.q.data = key
            await sin_runtime.guard(self.u, self.ctx)
            await self.click(key)
            self.assertNotIn("store_input", self.ctx.user_data)
            self.assertIs(sin_support.current(self.u), draft)
        sin_support.clear(self.u)
        store.preference(42, "bulk", sort="az", search="vip")
        await self.click("hub:s:bulk:resetsearch")
        self.assertEqual(store.preference(42, "bulk")["sort"], "az")
        store.preference(42, "bulk", search="vip")
        await self.click("hub:s:bulk:resetfilter")
        self.assertEqual(store.preference(42, "bulk"), dict(store.DEFAULT, search="vip"))

    async def test_search_limit_and_unavailable_recommendation(self):
        self.add()
        self.add("Other")
        change("storemeta", "2 | | | | 0 | 0 | 1")
        self.api.get_chat_member.return_value = NS(status="member")
        await self.click("hub:item:0:1")
        self.assertNotIn("hub:s:listvip:detail:0:2", self.page()[1])
        await self.click("hub:s:listvip:search")
        self.u.callback_query = None
        self.msg.text = "x" * 65
        with self.assertRaises(ApplicationHandlerStop):
            await sin_runtime.guard(self.u, self.ctx)
        self.assertEqual(store.preference(42, "listvip"), store.DEFAULT)
        self.assertNotIn("store_input", self.ctx.user_data)
