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

    def test_main_menu_uses_builtin_default_without_custom_welcome_module(self):
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=123),
            effective_user=SimpleNamespace(id=123, first_name="Test 👑"),
        )
        rendered_message = SimpleNamespace(message_id=456, photo=None)
        context = SimpleNamespace(bot=object(), user_data={})
        keyboard = object()

        with patch.object(sin_district, "_main_keyboard", return_value=keyboard), \
             patch("sin_banners.send_page", new=AsyncMock(return_value=rendered_message)) as send_page:
            result = asyncio.run(sin_district.show_shop_menu(update, context))

        self.assertIs(result, rendered_message)
        self.assertIn("Halo, Test 👑 ! ✨", send_page.await_args.args[3])
        self.assertIn("Silahkan lanjut ke menu selanjutnya untuk list ataupun borong VIP 🛍️", send_page.await_args.args[3])
        self.assertIn("Enjoy ya !!! 💗", send_page.await_args.args[3])
        self.assertIs(send_page.await_args.args[4], keyboard)
        self.assertNotIn("sin_welcome", __import__("sys").modules)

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
