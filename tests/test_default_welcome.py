import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sin_fileshare_db as db
import sin_district


class DefaultWelcomeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "startup.sqlite3")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.original_db_path
        self.tmp.cleanup()

    def test_init_db_removes_only_retired_welcome_setting(self):
        db.set_setting("welcome_message", "CUSTOM OLD MESSAGE")
        db.set_setting("protect_content", "ON")
        db.set_setting("maintenance", "OFF")

        db.init_db()

        self.assertIsNone(db.get_setting("welcome_message"))
        self.assertEqual(db.get_setting("protect_content"), "ON")
        self.assertEqual(db.get_setting("maintenance"), "OFF")

    def test_start_sends_fresh_menu_message_without_editing_old_message(self):
        import bot

        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=123),
            effective_user=SimpleNamespace(id=123, first_name="Test 👑"),
        )
        rendered_message = SimpleNamespace(message_id=789, photo=None)
        api = SimpleNamespace(
            send_message=AsyncMock(return_value=rendered_message),
            edit_message_text=AsyncMock(),
            edit_message_caption=AsyncMock(),
        )
        context = SimpleNamespace(bot=api, user_data={})
        keyboard = object()

        with patch.object(sin_district, "_main_keyboard", return_value=keyboard), \
             patch.object(sin_district, "save_menu_message") as save:
            result = asyncio.run(bot.send_start_menu(update, context))

        self.assertIs(result, rendered_message)
        api.send_message.assert_awaited_once()
        api.edit_message_text.assert_not_awaited()
        api.edit_message_caption.assert_not_awaited()
        args = api.send_message.await_args.kwargs
        self.assertEqual(args["chat_id"], 123)
        self.assertIn("Halo, Test 👑! ✨", args["text"])
        self.assertIn("USER ID", args["text"])
        self.assertIn("123", args["text"])
        self.assertIn("STATUS", args["text"])
        self.assertIn("SALDO", args["text"])
        self.assertIn("┌", args["text"])
        self.assertIn("│", args["text"])
        self.assertIn("0 VIP", args["text"])
        self.assertIn("Rp0", args["text"])
        self.assertNotIn("/n", args["text"])
        self.assertNotIn("\\n", args["text"])
        self.assertIs(args["reply_markup"], keyboard)
        save.assert_called_once_with(123, 123, 789, False)


    def test_active_vip_count_uses_current_membership_and_unique_channels(self):
        import bot

        sin_district.init_db()
        sin_district.add_product("VIP A", "test", 1000, "-100111")
        sin_district.add_product("VIP A duplicate", "test", 1000, "-100111")
        sin_district.add_product("VIP B", "test", 1000, "-100222")
        api = SimpleNamespace(
            get_chat_member=AsyncMock(side_effect=[
                SimpleNamespace(status="member"),
                SimpleNamespace(status="member"),
            ])
        )
        self.assertEqual(asyncio.run(bot._active_vip_count(api, 123)), 2)

        expired_api = SimpleNamespace(
            get_chat_member=AsyncMock(side_effect=[
                SimpleNamespace(status="left"),
                SimpleNamespace(status="kicked"),
            ])
        )
        self.assertEqual(asyncio.run(bot._active_vip_count(expired_api, 123)), 0)

    def test_cashback_balance_reads_existing_wallet_without_creating_one(self):
        import bot
        import cashback

        cashback.init_db()
        self.assertEqual(bot._cashback_balance_for_user(123), 0)
        with db.connection() as conn:
            conn.execute("INSERT INTO cashback_wallets(user_id,balance) VALUES(123,5000)")
        self.assertEqual(bot._cashback_balance_for_user(123), 5000)

    def test_no_custom_welcome_module_or_handlers_are_registered(self):
        import bot
        import sin_admin
        import sin_banners
        from telegram.ext import Application, CommandHandler

        app = (
            Application.builder()
            .token("123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN")
            .job_queue(None)
            .build()
        )
        sin_admin.register(app)
        sin_banners.register(app)
        sin_district.register(app)
        commands = {
            command
            for group in app.handlers.values()
            for handler in group
            if isinstance(handler, CommandHandler)
            for command in handler.commands
        }
        self.assertNotIn("setwelcome", commands)
        self.assertNotIn("getwelcome", commands)
        self.assertNotIn("resetwelcome", commands)
        self.assertFalse(hasattr(bot, "sin_welcome"))


if __name__ == "__main__":
    unittest.main()
