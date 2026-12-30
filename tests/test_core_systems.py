import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sin_fileshare_db as db
import bot as appbot
from force_subscribe import check_all_subscriptions


class WelcomeAndAdminHelpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "welcome.sqlite3")
        db.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    async def test_plain_start_sends_fresh_sin_district_menu_message(self):
        import sin_district
        message = SimpleNamespace(reply_text=AsyncMock())
        user = SimpleNamespace(first_name="Tester", id=44)
        update = SimpleNamespace(
            effective_user=user, effective_message=message,
            message=message, effective_chat=SimpleNamespace(id=44),
            callback_query=None,
        )
        sent = SimpleNamespace(message_id=789, photo=None)
        api = SimpleNamespace(send_message=AsyncMock(return_value=sent))
        context = SimpleNamespace(args=[], user_data={}, bot=api)
        with patch.object(appbot.storage, "list_required_channels", return_value=[]), \
             patch.object(sin_district, "_main_keyboard", return_value="main-keyboard"), \
             patch.object(sin_district, "save_menu_message") as save:
            await appbot.start(update, context)
        api.send_message.assert_awaited_once()
        self.assertEqual(api.send_message.await_args.kwargs["chat_id"], 44)
        self.assertIn("Halo, Tester! ✨", api.send_message.await_args.kwargs["text"])
        self.assertIn("USER ID", api.send_message.await_args.kwargs["text"])
        self.assertIn("44", api.send_message.await_args.kwargs["text"])
        self.assertIn("┌", api.send_message.await_args.kwargs["text"])
        self.assertIn("│", api.send_message.await_args.kwargs["text"])
        self.assertIn("STATUS", api.send_message.await_args.kwargs["text"])
        self.assertIn("0 VIP", api.send_message.await_args.kwargs["text"])
        self.assertIn("SALDO", api.send_message.await_args.kwargs["text"])
        self.assertIn("Rp0", api.send_message.await_args.kwargs["text"])
        self.assertEqual(api.send_message.await_args.kwargs["reply_markup"], "main-keyboard")
        save.assert_called_once_with(44, 44, 789, False)
        message.reply_text.assert_not_awaited()

    async def test_start_deep_link_still_delivers_file_without_welcome(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        user = SimpleNamespace(first_name="Tester", id=44)
        update = SimpleNamespace(
            effective_user=user, effective_message=message,
            message=message, effective_chat=SimpleNamespace(id=44),
            callback_query=None,
        )
        bot = SimpleNamespace(
            send_document=AsyncMock(return_value=SimpleNamespace(message_id=777)),
            send_message=AsyncMock(),
        )
        context = SimpleNamespace(
            args=["reusable-code"], user_data={}, bot=bot,
        )
        file_data = {"file_id": "telegram-file-id", "file_type": "document", "caption": "sample"}
        with patch.object(appbot.storage, "list_required_channels", return_value=[]), \
             patch.object(appbot.storage, "get_file", return_value=file_data), \
             patch.object(appbot, "auto_delete", new=AsyncMock()):
            await appbot.start(update, context)
        bot.send_document.assert_awaited_once_with(
            chat_id=44, document="telegram-file-id",
            caption="sample", protect_content=False,
        )
        self.assertNotIn("Halo, selamat datang", message.reply_text.await_args.args[0])

    async def test_direct_file_link_remains_blocked_until_force_subscribe_passes(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        user = SimpleNamespace(first_name="Tester", id=44)
        update = SimpleNamespace(
            effective_user=user, effective_message=message,
            message=message, effective_chat=SimpleNamespace(id=44),
            callback_query=None,
        )
        context = SimpleNamespace(args=["locked-code"], user_data={}, bot=SimpleNamespace())
        channel = {"chat_id": "-10099", "title": "Required", "join_url": "https://t.me/required"}
        with patch.object(appbot.storage, "list_required_channels", return_value=[channel]), \
             patch.object(appbot, "check_all_subscriptions", new=AsyncMock(return_value=[(channel, False)])), \
             patch.object(appbot.storage, "get_file") as get_file:
            await appbot.start(update, context)
        get_file.assert_not_called()
        self.assertIn("AKSES DIBATASI", message.reply_text.await_args.args[0])
        self.assertEqual(context.user_data["pending_file_code"], "locked-code")

    async def test_batch_deep_link_is_gated_before_batch_lookup(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        user = SimpleNamespace(first_name="Tester", id=45)
        update = SimpleNamespace(
            effective_user=user, effective_message=message, message=message,
            effective_chat=SimpleNamespace(id=45), callback_query=None,
        )
        context = SimpleNamespace(args=["b_locked-token"], user_data={}, bot=SimpleNamespace())
        channel = {"chat_id": "-10099", "title": "Required", "join_url": "https://t.me/required"}
        with patch.object(appbot.storage, "list_required_channels", return_value=[channel]), \
             patch.object(appbot, "check_all_subscriptions", new=AsyncMock(return_value=[(channel, False)])), \
             patch.object(appbot.storage, "get_batch_by_token") as get_batch:
            await appbot.start(update, context)
        get_batch.assert_not_called()
        self.assertEqual(context.user_data["pending_batch_token"], "b_locked-token")

    async def test_banned_user_cannot_resolve_single_file_link(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        user = SimpleNamespace(first_name="Banned", id=46)
        update = SimpleNamespace(
            effective_user=user, effective_message=message, message=message,
            effective_chat=SimpleNamespace(id=46), callback_query=None,
        )
        db.register_user(user)
        db.set_user_banned(46, True)
        context = SimpleNamespace(args=["blocked-link"], user_data={})
        with patch.object(appbot.storage, "get_file") as get_file:
            await appbot.start(update, context)
        get_file.assert_not_called()
        self.assertIn("diblokir", message.reply_text.await_args.args[0])

    async def test_admin_can_toggle_persistent_content_protection(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123), effective_message=message,
        )
        context = SimpleNamespace(args=["on"])
        with patch.object(appbot, "ADMIN_IDS", {123}):
            await appbot.setprotection(update, context)
            self.assertEqual(db.get_setting("protect_content"), "ON")
            context.args = ["off"]
            await appbot.setprotection(update, context)
        self.assertEqual(db.get_setting("protect_content"), "OFF")

    async def test_content_protection_status_is_admin_only(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123), effective_message=message,
        )
        context = SimpleNamespace()
        db.set_setting("protect_content", "ON")
        with patch.object(appbot, "ADMIN_IDS", {123}):
            await appbot.protection_status(update, context)
        self.assertIn("AKTIF", message.reply_text.await_args.args[0])

    async def test_admin_help_denies_non_admin(self):
        import admin_help_center
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=SimpleNamespace(id=999), effective_message=message)
        context = SimpleNamespace(application=SimpleNamespace(handlers={}))
        with patch.object(appbot, "ADMIN_IDS", {123}):
            await admin_help_center.admin_help(update, context)
        self.assertIn("hanya tersedia untuk admin", message.reply_text.await_args.args[0])

    async def test_admin_help_shows_registered_categories_instead_of_legacy_text_dump(self):
        from telegram.ext import Application, CommandHandler
        import admin_help_center
        app = (
            Application.builder()
            .token("123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN")
            .job_queue(None)
            .build()
        )
        command_names = (
            "addchannel", "delchannel", "channels", "testchannels",
            "users", "ban", "broadcast", "stats",
            "createbatch", "setbatchlimit", "district_addproduct",
            "district_products", "district_stock", "setbanner",
            "bannerlist", "deletebanner", "setproductbanner",
            "deleteproductbanner", "productbanners", "district_orders",
            "district_order", "district_retry", "kipaytest", "kipaystatus",
            "kipaysimulate", "settestichannel", "testichannel", "testimoni",
            "deltestichannel", "retrytestimoni", "backup", "dbstats",
            "dbcheck", "health", "botinfo", "uptime", "ping", "system",
            "activity", "logs", "setmaintenance",
            "setlogchannel", "userinfo", "unban", "banned", "userstats",
            "setprotection", "protection", "files", "fileinfo", "searchfile",
            "deletefile", "storage", "cleanup", "batches", "batchinfo",
            "deletebatch", "searchbatch", "batch_stats",
        )
        for name in command_names:
            app.add_handler(CommandHandler(name, lambda *_: None))
        admin_help_center.register(app)
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123), effective_message=message,
            effective_chat=SimpleNamespace(type="private"),
        )
        context = SimpleNamespace(application=app)
        with patch.object(appbot, "ADMIN_IDS", {123}):
            await admin_help_center.admin_help(update, context)
        text = message.reply_text.await_args.args[0]
        self.assertIn("SIN DISTRICT — ADMIN HELP CENTER", text)
        keyboard = message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
        labels = [button.text for row in keyboard for button in row]
        for category in ("HELP PRODUCT", "HELP BANNER", "HELP ORDER", "HELP PAYMENT",
                         "HELP CHANNEL", "HELP TESTIMONI", "HELP SYSTEM",
                         "HELP DATABASE", "HELP SECURITY", "HELP DEVELOPER"):
            self.assertIn(category, labels)
        self.assertEqual([len(row) for row in keyboard[:-1]], [2, 2, 2, 2, 2])
        self.assertEqual(keyboard[-1][0].text, "KEMBALI KE MENU UTAMA")


class PersistentLinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "test.sqlite3")
        db.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_link_is_reusable_and_survives_reopen(self):
        db.save_file("shared-code", "telegram-file-id", "document", "caption")
        first = db.get_file("shared-code")
        second = db.get_file("shared-code")
        self.assertEqual(first, second)
        self.assertEqual(first["file_id"], "telegram-file-id")
        self.assertIsNotNone(db.get_file("shared-code"))

    def test_concurrent_users_can_resolve_the_same_link(self):
        db.save_file("shared-concurrent", "stable-file-id", "video", "parallel")
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: db.get_file("shared-concurrent"), range(48)))
        self.assertEqual(len(results), 48)
        self.assertTrue(all(item["file_id"] == "stable-file-id" for item in results))

    def test_multiple_distinct_links_and_channel_config(self):
        db.save_file("code-a", "file-a", "document", None)
        db.save_file("code-b", "file-b", "video", "clip")
        self.assertEqual(db.get_file("code-a")["file_id"], "file-a")
        self.assertEqual(db.get_file("code-b")["file_id"], "file-b")
        db.add_required_channel("-1001", "Channel One", "https://t.me/channelone")
        db.add_required_channel("-1002", "Channel Two", "https://t.me/+invite")
        self.assertEqual(len(db.list_required_channels()), 2)
        self.assertTrue(db.remove_required_channel("-1001"))
        self.assertEqual(len(db.list_required_channels()), 1)



class BatchPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "batch.sqlite3")
        db.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_batch_with_two_and_five_files_is_reusable(self):
        for index in range(5):
            db.save_file(f"file-{index}", f"tg-{index}", "document", f"caption-{index}")
        db.save_batch("BATCH2", "b_token-two", 101, ["file-0", "file-1"])
        db.save_batch("BATCH5", "b_token-five", 202, ["file-0", "file-1", "file-2", "file-3", "file-4"])
        first = db.get_batch_by_token("b_token-two")
        second = db.get_batch_by_token("b_token-five")
        self.assertEqual([x["code"] for x in first["files"]], ["file-0", "file-1"])
        self.assertEqual([x["position"] for x in second["files"]], [1, 2, 3, 4, 5])
        self.assertEqual(db.get_batch_by_token("b_token-five")["owner_id"], 202)

    def test_batch_token_is_unique_and_access_count_persists(self):
        db.save_file("one", "tg-one", "document", None)
        db.save_batch("BATCH1", "b_shared", 1, ["one"])
        with self.assertRaises(Exception):
            db.save_batch("BATCH2", "b_shared", 2, ["one"])
        db.record_batch_access("BATCH1")
        db.record_batch_access("BATCH1")
        self.assertEqual(db.get_batch("BATCH1")["access_count"], 2)

    def test_deleted_batch_token_cannot_resolve_and_files_are_retained(self):
        db.save_file("keep", "tg-keep", "document", None)
        db.save_batch("BATCHDEL", "b_deleted", 1, ["keep"])
        self.assertTrue(db.deactivate_batch("BATCHDEL"))
        self.assertIsNone(db.get_batch_by_token("b_deleted"))
        self.assertIsNotNone(db.get_file("keep"))


class ForceSubscribeTests(unittest.IsolatedAsyncioTestCase):
    async def test_member_and_non_member_statuses(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status="member"),
            SimpleNamespace(status="left"),
        ]))
        channels = [
            {"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"},
            {"chat_id": "-1002", "title": "B", "join_url": "https://t.me/b"},
        ]
        result = await check_all_subscriptions(bot, 42, channels)
        self.assertEqual([joined for _, joined in result], [True, False])

    async def test_membership_is_rechecked_on_each_access(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status="member"),
            SimpleNamespace(status="left"),
        ]))
        channel = {"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"}
        first = await check_all_subscriptions(bot, 42, [channel])
        second = await check_all_subscriptions(bot, 42, [channel])
        self.assertTrue(first[0][1])
        self.assertFalse(second[0][1])
        self.assertEqual(bot.get_chat_member.await_count, 2)

    async def test_restricted_user_only_passes_when_is_member_is_true(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=[
            SimpleNamespace(status="restricted", is_member=True),
            SimpleNamespace(status="restricted", is_member=False),
        ]))
        channel = {"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"}
        first = await check_all_subscriptions(bot, 42, [channel])
        second = await check_all_subscriptions(bot, 42, [channel])
        self.assertTrue(first[0][1])
        self.assertFalse(second[0][1])

    async def test_api_error_is_not_treated_as_joined(self):
        from telegram.error import TimedOut
        bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=TimedOut("timeout")))
        channels = [{"chat_id": "-1001", "title": "A", "join_url": "https://t.me/a"}]
        result = await check_all_subscriptions(bot, 42, channels)
        self.assertFalse(result[0][1])
        self.assertTrue(result[0][0]["_check_error"])


if __name__ == "__main__":
    unittest.main()
