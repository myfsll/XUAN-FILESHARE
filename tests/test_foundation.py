"""Offline V1.0 integration tests. No live Telegram or KiPay requests."""
import asyncio
import logging
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telegram.ext import Application, ApplicationHandlerStop, CommandHandler

import bot
import cashback
import sin_admin
import sin_district as shop
import sin_fileshare_db as db
import sin_runtime as runtime
from payment import store, webhook
from test_kipay_webhook_validation import FakeWebhookRequest


class Foundation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.enterContext(patch.object(db, "DB_PATH", str(self.path / "copy.sqlite")))
        self.enterContext(patch.dict(os.environ, {"KIPAY_MODE": "sandbox",
            "KIPAY_WEBHOOK_SECRET": "test-secret", "KIPAY_API_KEY": ""}))
        self.enterContext(patch.object(bot, "ADMIN_IDS", {99}))
        self.original = self.path / "original.sqlite"
        with closing(sqlite3.connect(self.original)) as conn:
            conn.executescript("""
                CREATE TABLE shared_files(code TEXT PRIMARY KEY, file_id TEXT NOT NULL,
                file_type TEXT NOT NULL, caption TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
                INSERT INTO shared_files VALUES('old','tg1','document','caption',CURRENT_TIMESTAMP);
            """)
        shutil.copyfile(self.original, db.DB_PATH)
        self.restart()
        self.user = NS(id=42, first_name="Ayu", username="ayu")
        self.msg = NS(chat_id=42, message_id=6, text="menu", photo=None,
                      reply_text=AsyncMock(), edit_text=AsyncMock())
        self.update = NS(effective_user=self.user, effective_chat=NS(id=42, type="private"),
                         effective_message=self.msg, message=self.msg, callback_query=None)
        self.api = NS(send_document=AsyncMock(return_value=NS(message_id=12)),
                      send_message=AsyncMock(return_value=NS(message_id=44)),
                      edit_message_text=AsyncMock(), delete_message=AsyncMock(),
                      create_chat_invite_link=AsyncMock(return_value=NS(invite_link="https://t.me/+mock")),
                      get_chat_member=AsyncMock(return_value=NS(status="member")))
        self.app = NS(bot=self.api, bot_data={})
        self.context = NS(user_data={}, bot=self.api, application=self.app, args=[])

    def restart(self):
        db.init_db()
        shop.init_db()
        store.init_payment_db()
        cashback.init_db()

    async def test_copy_migration_restart_single_batch_and_cleanup(self):
        db.save_batch("B", "b_old", 99, ["old"])
        db.set_setting("protect_content", "ON")
        self.restart()
        with closing(sqlite3.connect(self.original)) as conn:
            self.assertEqual(len(conn.execute("PRAGMA table_info(shared_files)").fetchall()), 5)
        for token in ["b_old", "old"]:
            self.context.args = [token]
            await bot.start(self.update, self.context)
        self.assertEqual(self.api.send_document.await_count, 2)
        self.assertTrue(self.api.send_document.await_args.kwargs["protect_content"])
        shop.save_menu_message(42, 42, 44)
        runtime.schedule(42, 44, 0)
        self.restart()
        with patch("sin_runtime.time.time", return_value=9999999999):
            await runtime.delete_due(self.api)
            await runtime.delete_due(self.api)
        self.api.delete_message.assert_awaited_once_with(chat_id=42, message_id=12)
        self.assertEqual(db.get_batch_by_token("b_old")["access_count"], 1)
        self.assertEqual(db.database_stats()["integrity"], "ok")

    async def test_admin_denied_and_owner_guard(self):
        await bot.createbatch(self.update, self.context)
        await sin_admin.backup(self.update, self.context)
        self.assertFalse(self.context.user_data)
        self.update.callback_query = NS(answer=AsyncMock())
        await bot.batch_upload_callback(self.update, self.context)
        self.update.callback_query.answer.assert_awaited_once()
        self.update.effective_chat = NS(id=-100, type="group")
        with self.assertRaises(ApplicationHandlerStop):
            await runtime.guard(self.update, self.context)
        with patch.object(bot, "ADMIN_IDS", {42}):
            await bot.handle_upload(self.update, self.context)
        self.api.send_document.assert_not_awaited()

    async def test_rate_window_and_redaction(self):
        with patch.object(runtime, "_windows", runtime.OrderedDict()):
            for _ in range(12):
                await runtime.guard(self.update, self.context)
            with self.assertRaises(ApplicationHandlerStop):
                await runtime.guard(self.update, self.context)
        record = logging.makeLogRecord({"msg": "URL test-secret"})
        self.assertNotIn("test-secret", runtime.SafeFormatter().format(record))

    async def test_snapshot_and_broadcast_pages(self):
        with db.connection() as conn:
            conn.executemany("INSERT INTO users(user_id) VALUES(?)", [(i,) for i in range(1, 203)])
        self.context.args = ["Info"]
        with patch.object(bot, "ADMIN_IDS", {42}):
            await sin_admin.broadcast(self.update, self.context)
        db.set_user_banned(123, True)
        self.assertEqual(len(list(sin_admin._recipients(1))), 201)
        snapshot = self.path / "backup.sqlite"
        await asyncio.to_thread(sin_admin._snapshot, snapshot)
        with closing(sqlite3.connect(snapshot)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM users").fetchone()[0], 202)

    async def test_command_registration(self):
        with patch.object(runtime, "configure_logging"), patch.object(bot, "BOT_TOKEN", "123456:offline"), patch.object(
                Application, "run_polling", autospec=True) as run:
            bot.main()
        handlers = run.call_args.args[0].handlers
        names = [name for h in handlers[0] if isinstance(h, CommandHandler) for name in h.commands]
        self.assertEqual([n for n in names if names.count(n) > 1], [])
        self.assertTrue({"start", "admin", "createbatch", "district", "order"} <= set(names))
        self.assertIs(handlers[-1][0].callback, runtime.guard)

    async def test_shop_menu_routes(self):
        shop.add_product("VIP", "VIP", 10000, "-100111", stock=3)
        q = NS(message=self.msg, from_user=self.user, answer=AsyncMock())
        self.update.callback_query = q
        for action in ("district:listvip", "listvip:back", "district:bulk_vip",
                       "bulk:toggle:1", "bulk:clear", "bulk:back", "district:history",
                       "district:help", "district:menu"):
            with self.subTest(action=action):
                q.data = action
                q.answer.reset_mock()
                await shop.callback(self.update, self.context)
                q.answer.assert_awaited_once()
        self.assertEqual(shop.get_cart_items(42, "bulk"), {})
        self.assertTrue(shop.get_menu_message(42, 42))

    def order(self):
        pid = shop.add_product("VIP", "VIP", 10000, "-100111", stock=3)
        return shop.create_order(42, {str(pid): 1})["order_ref"]

    async def test_rollback_and_unverified_delivery(self):
        ref = self.order()
        with patch.object(shop, "_event", side_effect=sqlite3.IntegrityError):
            with self.assertRaises(sqlite3.IntegrityError):
                shop.attach_payment(ref, {"trx_id": "SBX-1", "amount": 10000})
        self.assertIsNone(store.get_payment_by_ref(ref))
        self.assertEqual(shop.get_order(ref)["status"], "creating_payment")
        shop.attach_payment(ref, {"trx_id": "SBX-1", "amount": 10000})
        shop._set_order_status(ref, "preparing")
        await shop.deliver_paid_order(self.app, ref)
        self.api.create_chat_invite_link.assert_not_awaited()

    async def test_concurrent_checkout(self):
        pid = shop.add_product("VIP", "VIP", 10000, "-100111", stock=2)
        async def checkout():
            return await asyncio.to_thread(shop.create_order, 42, {str(pid): 1}, idempotency_key="one")
        orders = await asyncio.gather(checkout(), checkout())
        self.assertEqual(orders[0]["order_ref"], orders[1]["order_ref"])
        self.assertEqual(shop.get_product(pid)["stock"], 1)

    async def test_signed_replay_after_restart_and_testimonial_failure(self):
        ref = self.order()
        shop.attach_payment(ref, {"trx_id": "SBX-1", "amount": 10000})
        latest = dict(trx_id="SBX-1", amount=10000, note=ref, status="paid")
        self.assertFalse(store.matches_invoice(store.get_payment_by_ref(ref), dict(latest, amount=10000.5)))
        gateway = NS(get_transaction=AsyncMock(return_value=latest))
        self.enterContext(patch.object(webhook, "get_gateway", return_value=gateway))
        self.enterContext(patch.object(webhook, "_application", self.app))
        self.enterContext(patch("payment.testimonials.publish_testimonial", new=AsyncMock()))
        self.enterContext(patch.object(shop, "_create_testimonial", side_effect=sqlite3.DatabaseError))
        request = FakeWebhookRequest({"event": "transaction.paid", "transaction": {"trx_id": "SBX-1"}})
        await webhook.webhook_handler(request)
        self.restart()
        await webhook.webhook_handler(request)
        self.assertEqual(shop.get_order(ref)["status"], "completed")
        self.assertEqual(shop.get_product(1)["sold_count"], 1)
        self.api.create_chat_invite_link.assert_awaited_once()
        self.api.send_message.assert_awaited_once()
        self.assertIn("https://t.me/+mock", self.api.send_message.await_args.args[1])

    async def test_ambiguous_timeout_requires_admin_review(self):
        from telegram.error import TimedOut
        ref = self.order()
        shop.attach_payment(ref, {"trx_id": "SBX-1", "amount": 10000})
        store.update_payment_status("SBX-1", {"status": "paid"})
        shop.mark_paid(ref)
        self.api.send_message.side_effect = TimedOut("unknown result")
        with patch.object(shop, "_notify_admins", new=AsyncMock()) as notify:
            await shop.deliver_paid_order(self.app, ref)
            await shop.deliver_paid_order(self.app, ref)
            notify.assert_awaited_once()
        self.assertEqual(shop.get_order(ref)["status"], "delivering")
        self.api.send_message.assert_awaited_once()

    async def test_start_stop_cleanup(self):
        await bot._payment_post_init(self.app)
        task = self.app.bot_data["cleanup"]
        await asyncio.sleep(0)
        await bot._payment_post_shutdown(self.app)
        self.assertTrue(task.done())
        self.assertIsNone(webhook._testimonial_retry_task)

    async def test_pending_batch_replaced_by_single(self):
        self.context.user_data["pending_batch_token"] = "b_stale"
        self.context.args = ["old"]
        with patch.object(bot, "subscription_gate", new=AsyncMock(return_value=False)):
            await bot.start(self.update, self.context)
        self.assertEqual(self.context.user_data, {"pending_file_code": "old"})

    async def test_admin_native_welcome_dict(self):
        with patch("set_txt.send_template_message", new=AsyncMock(return_value={"message_id": 333})):
            await bot.send_start_menu(self.update, self.context)
        self.assertEqual(shop.get_menu_message(42, 42)["message_id"], 333)
