"""Offline scenarios for V1.1 against migrated SQLite and real PTB keyboards."""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telegram.error import BadRequest, TimedOut, RetryAfter
from telegram.ext import ApplicationHandlerStop

import bot
import cashback
import keyboard_layout
import set_txt
import sin_banners as banners
import sin_district as shop
import sin_fileshare_db as db
import sin_hub as hub
import sin_support as support
import sin_ui as ui
from payment import store


def callbacks(markup):
    return [btn.callback_data for row in markup.inline_keyboard for btn in row if btn.callback_data]


class HubTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", os.path.join(temp, "hub.sqlite")))
        self.enterContext(patch.dict(os.environ, {"KIPAY_MODE": "sandbox", "KIPAY_API_KEY": ""}))
        self.enterContext(patch.object(bot, "ADMIN_IDS", {777}))
        self.enterContext(patch.object(support, "_drafts", support.OrderedDict()))
        db.init_db()
        shop.init_db()
        cashback.init_db()
        store.init_payment_db()
        banners.init_db()
        self.user = NS(id=42, first_name="<Ayu>", last_name="& Co", username=None)
        db.register_user(self.user)
        self.msg = NS(chat_id=42, message_id=8, text="menu", photo=None, caption=None,
                      reply_text=AsyncMock(), edit_text=AsyncMock(), edit_caption=AsyncMock(),
                      edit_media=AsyncMock(), edit_reply_markup=AsyncMock(), delete=AsyncMock(),
                      reply_photo=AsyncMock(return_value=NS(message_id=67)))
        self.msg.edit_text.return_value = self.msg
        self.msg.edit_caption.return_value = self.msg
        self.q = NS(message=self.msg, from_user=self.user, data="", id="sandbox-action", answer=AsyncMock())
        self.update = NS(effective_user=self.user, effective_chat=NS(id=42, type="private"),
                         effective_message=self.msg, message=self.msg, callback_query=self.q)
        self.api = NS(send_message=AsyncMock(return_value=NS(message_id=18)),
                      send_photo=AsyncMock(return_value=NS(message_id=14, photo=["saved"])),
                      get_chat_member=AsyncMock(return_value=NS(status="member")))
        self.ctx = NS(args=[], bot=self.api, application=NS(bot=self.api), user_data={})

    async def click(self, route):
        self.q.data = route
        self.q.answer.reset_mock()
        self.update.callback_query = self.q
        if route.startswith("hub:"):
            await hub.callback(self.update, self.ctx)
        else:
            await shop.callback(self.update, self.ctx)
        self.q.answer.assert_awaited_once()

    def rendered(self):
        args = self.msg.edit_text.await_args
        return args.args[0], callbacks(args.kwargs["reply_markup"])

    def product(self, name="VIP", chat="-1001"):
        return shop.add_product(name, "deskripsi", 12500, chat)

    def order(self, pid, uid=42, paid=False):
        ref = shop.create_order(uid, {str(pid): 1})["order_ref"]
        trx = "SBX-" + ref
        shop.attach_payment(ref, dict(trx_id=trx, amount=12501, unique_code=1, status="pending"))
        if paid:
            store.update_payment_status(trx, {"status": "paid"})
            shop.mark_paid(ref)
        return ref

    def test_greeting_and_time(self):
        for hour, label in [(4,"malam"),(5,"pagi"),(10,"pagi"),(11,"siang"),
                            (14,"siang"),(15,"sore"),(17,"sore"),(18,"malam")]:
            self.assertEqual(ui.greeting(datetime(2027,1,2,hour,59,tzinfo=ui.WIB)), "Selamat " + label)
        self.assertEqual(ui.timestamp("2027-01-01 20:00:00"), "02/01/2027 · 03.00 WIB")
        self.assertEqual(ui.timestamp(None), "Belum tersedia")

    async def test_start_fresh_and_custom_template(self):
        self.update.callback_query = None
        await bot.start(self.update, self.ctx)
        data = self.api.send_message.await_args.kwargs
        self.assertIn("S I N - H U B", data["text"])
        self.assertIn("Selamat ", data["text"])
        self.assertEqual(list(map(len, data["reply_markup"].inline_keyboard)), [2,2,1])
        self.assertEqual(callbacks(data["reply_markup"]), ["district:listvip","district:bulk_vip",
                         "hub:profile","district:history","district:help"])
        tpl = "{first_name}|{full_name}|{user_id}|{username}|{greeting}|{vip_count}|{cashback_balance}|{NAME}"
        set_txt.set_text("welcome", tpl)
        await bot.start(self.update, self.ctx)
        self.assertEqual(self.api.send_message.await_count, 2)
        self.assertIn("&lt;Ayu&gt;|&lt;Ayu&gt; &amp; Co|42|-|Selamat", self.api.send_message.await_args.kwargs["text"])
        self.assertEqual(set_txt.get_text("welcome"), tpl)
        self.msg.edit_text.assert_not_awaited()

    async def test_profile_and_owner(self):
        product = self.product()
        self.product("VIP duplicate")
        self.order(product, paid=True)
        self.order(product)
        self.order(product, 7, True)
        with db.connection() as conn:
            conn.execute("INSERT OR REPLACE INTO cashback_wallets(user_id,balance) VALUES(42,7500)")
        await self.click("hub:profile")
        text, keys = self.rendered()
        for item in ["&lt;Ayu&gt; &amp; Co · -", "Rp7.500", "Rp12.500", "VIP aktif · <b>1",
                     "Total pesanan · 2", "Pesanan lunas · 1", "WIB"]:
            self.assertIn(item, text)
        self.assertIn("hub:cash", keys)
        self.api.get_chat_member.assert_awaited_once()
        await self.click("hub:cash")
        self.assertIn("Rp7.500", self.rendered()[0])
        await self.click("hub:vip:0")
        self.assertIn("• VIP", self.rendered()[0])
        self.msg.chat_id = 9
        self.msg.edit_text.reset_mock()
        await self.click("hub:profile")
        self.assertTrue(self.q.answer.await_args.kwargs["show_alert"])
        self.msg.edit_text.assert_not_awaited()

    async def test_shortcut_and_empty(self):
        self.update.callback_query = None
        await hub.shortcut(self.update, self.ctx)
        self.assertIn("PROFIL SAYA", self.api.send_message.await_args.kwargs["text"])
        await shop.history_command(self.update, self.ctx)
        self.assertIn("belum memiliki riwayat", self.api.send_message.await_args.kwargs["text"])
        await self.click("hub:vip:0")
        self.assertIn("belum memiliki VIP", self.rendered()[0])

    async def test_read_only_history_back_restart_and_ownership(self):
        pid = self.product()
        refs = [self.order(pid) for _ in range(7)]
        other = self.order(pid, uid=999)
        with patch.object(shop, "refresh_order_payment", new=AsyncMock()) as refresh, \
             patch.object(shop, "deliver_paid_order", new=AsyncMock()) as deliver:
            await self.click("hub:orders:p:0")
            keys = self.rendered()[1]
            self.assertEqual([k.split(":")[-1] for k in keys if k.startswith("hub:detail")], refs[::-1][:5])
            await self.click("hub:orders:p:1")
            self.ctx.user_data.clear()
            self.assertIn("hub:profile", self.rendered()[1])
            await self.click(self.rendered()[1][0])
            self.assertIn("hub:orders:p:1", self.rendered()[1])
            self.assertIn(refs[1], self.rendered()[0])
            await self.click(f"district:track:{refs[1]}")
            await self.click(f"hub:detail:p:1:{other}")
            self.assertEqual(self.rendered()[0], ui.DENIED)
            await self.click("hub:home")
            self.assertIn("SIN-HUB", self.rendered()[0])
            refresh.assert_not_awaited()
            deliver.assert_not_awaited()

    async def test_invoice_is_never_replaced(self):
        ref = self.order(self.product())
        shop.set_order_messages(ref, 42, 8, 9)
        await self.click("district:menu")
        await self.click("district:track:" + ref)
        self.msg.edit_text.assert_not_awaited()
        self.msg.delete.assert_not_awaited()
        self.assertEqual(self.api.send_message.await_count, 2)
        self.assertEqual(shop.get_order(ref)["status"], "awaiting_payment")

    async def test_catalog_position_and_bulk_replay(self):
        db.set_setting("store_page_size","6")
        for i in range(8):
            self.product(f"Produk {i}")
        await self.click("district:listvip")
        self.assertIn("hub:listvip:1", self.rendered()[1])
        await self.click("hub:listvip:1")
        await self.click(self.rendered()[1][0])
        self.assertIn("KONFIRMASI", self.rendered()[0])
        await self.click(next(k for k in self.rendered()[1] if k.startswith("hub:cancel:")))
        self.assertIn("hub:item:1:7", self.rendered()[1])
        for _ in range(2):
            await self.click("hub:pick:1:7:1")
        await self.click("hub:home")
        self.assertEqual(shop.get_cart_items(42, "bulk"), {"7": 1})
        await self.click("hub:bulk:0")
        self.assertIn("Rp12.500", self.rendered()[0])
        await self.click("hub:clear:0")
        self.assertEqual(shop.get_cart_items(42, "bulk"), {})

    async def test_mock_bulk_checkout_banner(self):
        shop.toggle_cart_item(42, "bulk", self.product())
        banners.save_banner("checkout", "banner", 777)
        self.msg.text, self.msg.photo, self.msg.caption = None, [NS(file_id="banner")], "VIP"
        gateway = NS(create_transaction=AsyncMock(return_value=dict(amount=12500, status="pending",
                     mode="sandbox", trx_id="SBX-BULK")), get_qr_png=AsyncMock(return_value=b"QR"))
        with patch.object(shop, "get_gateway", return_value=gateway):
            await self.click("bulk:checkout")
            gateway.create_transaction.assert_not_awaited()
            keys = callbacks(self.msg.edit_caption.await_args.kwargs["reply_markup"])
            self.msg.edit_caption.assert_awaited_once()
            self.msg.edit_caption.reset_mock()
            await self.click(next(k for k in keys if ":pay:" in k))
        self.msg.reply_photo.assert_awaited_once()
        self.msg.edit_caption.assert_awaited_once()
        self.assertEqual(shop.list_user_orders(42)[0]["status"], "awaiting_payment")

    async def test_report_replay_escape_and_admin(self):
        await self.click("district:help")
        self.assertTrue(all("hub:report:" + cat in self.rendered()[1] for cat in support.CATEGORIES))
        await self.click("hub:report:bug")
        await self.click("hub:report:bug")
        self.msg.text = "<test> & data"
        with self.assertRaises(ApplicationHandlerStop):
            await support.receive(self.update, self.ctx)
        send = callbacks(self.msg.reply_text.await_args.kwargs["reply_markup"])[0]
        await self.click(send)
        self.assertIn("terkirim", self.rendered()[0])
        await self.click(send)
        self.api.send_message.assert_awaited_once()
        self.assertIn("&lt;test&gt; &amp; data", self.api.send_message.await_args.args[1])
        self.assertIsNone(support._lookup(offset=1))
        self.update.callback_query = None
        await support.reports(self.update, self.ctx)
        self.assertEqual(self.msg.reply_text.await_args.args[0], ui.DENIED)
        with patch.object(bot, "ADMIN_IDS", {42}):
            await support.reports(self.update, self.ctx)
        self.assertIn("Laporkan bug", self.msg.reply_text.await_args.args[0])

    async def test_cancel_expiry_invalid_callback(self):
        await self.click("hub:report:pay")
        await self.click(self.rendered()[1][0])
        self.assertIsNone(support.current(self.update))
        draft = support.begin(self.update, "vip")
        draft["until"] = 0
        await self.click("hub:send:" + draft["token"])
        self.assertEqual(self.q.answer.await_args.args[0], ui.EXPIRED)
        await self.click("hub:bad")
        self.assertIn(ui.EXPIRED, self.rendered()[0])
        self.assertIsNone(support._lookup())
        with self.assertRaises(ValueError):
            keyboard_layout.action("x", "👑" * 17)

    async def test_banner_edit_fallback_and_timeout(self):
        banners.save_banner("profile", "photo", 777)
        self.msg.photo = [NS(file_id="photo")]
        await self.click("hub:profile")
        self.msg.edit_caption.assert_awaited_once()
        banners.save_banner("profile", "new", 777)
        await self.click("hub:profile")
        self.msg.edit_media.assert_awaited_once()
        self.msg.edit_media.side_effect = BadRequest("Message is not modified")
        await self.click("hub:profile")
        self.api.send_message.assert_not_awaited()
        self.msg.edit_media.side_effect = BadRequest("Message to edit not found")
        self.api.send_photo.side_effect = BadRequest("invalid file")
        await self.click("hub:profile")
        self.api.send_message.assert_awaited_once()
        for err in (TimedOut(), RetryAfter(1)):
            self.msg.edit_media.side_effect = err
            await self.click("hub:profile")
        self.api.send_message.assert_awaited_once()
        self.q.answer.side_effect = BadRequest("Query is too old")
        await self.click("hub:home")
        self.msg.delete.assert_not_awaited()

    async def test_files_only_admin_and_configured_duration(self):
        for route in ("hub:files", "hub:guide", "hub:upload", "hub:batch"):
            await self.click(route)
            self.assertNotIn("hub:files", self.rendered()[1])
            self.assertNotIn("hub:batch", self.rendered()[1])
        await bot.createbatch(self.update, self.ctx)
        self.assertNotIn("sin_batch_upload", self.ctx.user_data)
        with patch.object(bot, "ADMIN_IDS", {42}):
            await self.click("hub:files")
            self.assertNotIn("hub:upload", self.rendered()[1])
            await bot.createbatch(self.update, self.ctx)
            self.assertEqual(self.ctx.user_data["sin_batch_upload"]["owner_id"], 42)

    async def test_list_checkout_double_click_and_verification(self):
        pid = self.product()
        await self.click(f"hub:item:0:{pid}")
        confirm = self.rendered()[1][0]
        gateway = NS(create_transaction=AsyncMock(return_value=dict(amount=12500, status="pending",
                     mode="sandbox", trx_id="SBX-LIST")), get_qr_png=AsyncMock(return_value=b"QR"))
        with patch.object(shop, "get_gateway", return_value=gateway):
            await self.click(confirm)
            gateway.create_transaction.assert_not_awaited()
            pay = next(k for k in self.rendered()[1] if ":pay:" in k)
            await self.click(pay)
            await self.click(pay)
        gateway.create_transaction.assert_awaited_once()
        self.msg.reply_photo.assert_awaited_once()
        ref = shop.list_user_orders(42)[0]["order_ref"]
        self.msg.message_id = 99
        with patch.object(shop, "refresh_order_payment", new=AsyncMock(return_value=shop.get_order(ref))) as verify:
            await self.click(f"hub:detail:h:0:{ref}")
            verify.assert_not_awaited()
            await self.click(self.rendered()[1][0])
            verify.assert_awaited_once_with(self.ctx.application, ref)

    async def test_welcome_banner_and_native_template(self):
        self.update.callback_query = None
        banners.save_banner("welcome", "welcome-photo", 777)
        set_txt.set_native_rich_message("welcome", {"blocks": [{"type":"paragraph","text":"{greeting}, {first_name}"}]})
        with patch.object(set_txt, "send_native_rich_message", new=AsyncMock(return_value={"message_id": 33})) as native:
            await bot.start(self.update, self.ctx)
            self.assertIn("<Ayu>", native.await_args.args[2]["blocks"][0]["text"])
            self.assertEqual(self.api.send_photo.await_args.kwargs["photo"], "welcome-photo")
            await self.click("hub:home")
            self.assertEqual(native.await_count, 2)
            self.assertIsNotNone(native.await_args.kwargs["reply_markup"])
        self.assertEqual(banners.get_banner("welcome"), "welcome-photo")

    async def test_support_admin_unreachable_and_restart(self):
        await self.click("hub:report:vip")
        self.msg.text = "Tidak bisa masuk"
        with self.assertRaises(ApplicationHandlerStop):
            await support.receive(self.update, self.ctx)
        token = support.current(self.update)["token"]
        self.api.send_message.side_effect = BadRequest("chat not found")
        await self.click("hub:send:" + token)
        self.assertIn("belum terkirim", self.rendered()[0])
        db.init_db()
        self.assertEqual(support._lookup()["notified"], 0)
        self.assertEqual(support._lookup()["body"], self.msg.text)

    async def test_admin_commands_and_stale_button(self):
        import admin_control_panel
        import admin_help_center
        from telegram.ext import Application
        self.update.callback_query = None
        self.ctx.application = Application.builder().token("123456:offline").job_queue(None).build()
        hub.register(self.ctx.application)
        admin_control_panel.register(self.ctx.application)
        admin_help_center.register(self.ctx.application)
        with patch.object(bot, "ADMIN_IDS", {42}):
            await admin_control_panel.open_panel(self.update, self.ctx)
            self.assertIn("ADMIN CONTROL", self.msg.reply_text.await_args.args[0])
            await admin_help_center.admin_help(self.update, self.ctx)
            self.assertIn("ADMIN HELP CENTER", self.msg.reply_text.await_args.args[0])
        self.update.callback_query = self.q
        await hub.unknown(self.update, self.ctx)
        self.q.answer.assert_awaited_once()

    async def test_stale_price_confirmation_is_rejected(self):
        pid = self.product()
        await self.click(f"hub:item:0:{pid}")
        confirm = self.rendered()[1][0]
        with db.connection() as conn:
            conn.execute("UPDATE district_products SET price=15000 WHERE product_id=?", (pid,))
        with patch.object(shop, "get_gateway") as gateway:
            await self.click(confirm)
            gateway.assert_not_called()
        self.assertFalse(shop.list_user_orders(42))

    async def test_files_force_subscribe_and_batch_cancel(self):
        with patch.object(bot, "ADMIN_IDS", {42}), patch.object(bot, "subscription_gate", new=AsyncMock(return_value=False)):
            await bot.createbatch(self.update, self.ctx)
            self.assertNotIn("sin_batch_upload", self.ctx.user_data)
        with patch.object(bot, "ADMIN_IDS", {42}):
            await bot.createbatch(self.update, self.ctx)
            self.q.data = "sin_batch_cancel"
            self.q.edit_message_text = AsyncMock()
            await bot.batch_upload_callback(self.update, self.ctx)
            self.assertNotIn("sin_batch_upload", self.ctx.user_data)
            self.assertIn("hub:home", callbacks(self.q.edit_message_text.await_args.kwargs["reply_markup"]))

    async def test_no_fileshare_shortcuts_any_user_page(self):
        import sin_batch
        for route in ("hub:home","hub:profile","hub:cash","hub:vip:0","district:history",
                      "district:help","district:listvip","district:bulk_vip","hub:files"):
            with self.subTest(route=route):
                await self.click(route)
                data = self.msg.edit_text.await_args.kwargs["reply_markup"].to_dict()
                for row in data["inline_keyboard"]:
                    for button in row:
                        self.assertNotRegex(button["text"].lower(),
                            r"file\s*share|my files|file manager|upload file|batch file|download center")
                        self.assertNotIn(button.get("callback_data"), {
                            "hub:files","hub:upload","hub:batch","hub:guide","hub:report:file"})
        self.assertEqual(callbacks(sin_batch.upload_keyboard()),
                         ["sin_batch_add", "sin_batch_finish", "sin_batch_cancel"])
