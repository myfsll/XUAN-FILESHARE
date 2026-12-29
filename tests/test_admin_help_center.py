import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram import InlineKeyboardButton
from telegram.ext import Application, CallbackQueryHandler, CommandHandler

import admin_help_center
from keyboard_layout import build_single_column_keyboard, build_two_column_keyboard


class KeyboardLayoutTests(unittest.TestCase):
    def test_two_column_builder_keeps_order_and_max_two(self):
        buttons = [InlineKeyboardButton(str(i), callback_data=str(i)) for i in range(5)]
        rows = build_two_column_keyboard(buttons).inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 2, 1])
        self.assertEqual([button.text for row in rows for button in row], list("01234"))

    def test_single_column_builder_places_each_button_on_own_row(self):
        buttons = [InlineKeyboardButton(str(i), callback_data=str(i)) for i in range(4)]
        rows = build_single_column_keyboard(buttons).inline_keyboard
        self.assertEqual([len(row) for row in rows], [1, 1, 1, 1])


class AdminHelpCenterTests(unittest.TestCase):
    def setUp(self):
        self.app = (
            Application.builder()
            .token("123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN")
            .job_queue(None)
            .build()
        )
        import sin_admin, sin_banners, sin_district
        from payment import testimonials
        sin_admin.register(self.app)
        sin_banners.register(self.app)
        sin_district.register(self.app)
        testimonials.register(self.app)
        for name in ("addchannel", "delchannel", "channels", "testchannels",
                     "kipaytest", "kipaystatus", "kipaysimulate"):
            self.app.add_handler(CommandHandler(name, lambda *_: None))
        admin_help_center.register(self.app)

    def test_help_command_and_namespaced_callback_are_registered(self):
        commands = {
            command for handlers in self.app.handlers.values()
            for handler in handlers if isinstance(handler, CommandHandler)
            for command in handler.commands
        }
        self.assertIn("help", commands)
        self.assertNotIn("setwelcome", commands)
        self.assertNotIn("getwelcome", commands)
        self.assertNotIn("resetwelcome", commands)
        self.assertEqual(sum(1 for handlers in self.app.handlers.values()
                             for handler in handlers
                             if isinstance(handler, CommandHandler) and "help" in handler.commands), 1)
        callbacks = [
            handler for handlers in self.app.handlers.values()
            for handler in handlers if isinstance(handler, CallbackQueryHandler)
        ]
        self.assertTrue(any(h.pattern and h.pattern.match("admin_help:home") for h in callbacks))

    def test_admin_help_callback_prefix_is_unique(self):
        patterns = [
            handler.pattern.pattern
            for handlers in self.app.handlers.values()
            for handler in handlers
            if isinstance(handler, CallbackQueryHandler) and handler.pattern
        ]
        self.assertEqual(sum(1 for pattern in patterns if pattern == r"^admin_help:"), 1)

    def test_categories_only_include_registered_commands(self):
        categories = admin_help_center._available_categories(self.app)
        self.assertIn("product", categories)
        self.assertIn("banner", categories)
        self.assertIn("channel", categories)
        self.assertNotIn("unused", categories)
        self.assertTrue(all(commands for _, commands in categories.values()))

    def test_admin_help_rejects_group_chat(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123),
            effective_message=message,
            effective_chat=SimpleNamespace(type="supergroup"),
        )
        context = SimpleNamespace(application=self.app)
        with patch("bot.ADMIN_IDS", {123}):
            import asyncio
            asyncio.run(admin_help_center.admin_help(update, context))
        message.reply_text.assert_awaited_once()
        self.assertIn("chat pribadi", message.reply_text.await_args.args[0])

    def test_home_keyboard_has_two_columns_and_final_main_button(self):
        rows = admin_help_center._home_keyboard(self.app).inline_keyboard
        self.assertTrue(all(len(row) <= 2 for row in rows))
        self.assertEqual(rows[-1][0].text, "KEMBALI KE MENU UTAMA")
        self.assertEqual(rows[-1][0].callback_data, "admin_help:main")

    def test_admin_can_open_category_detail_with_navigation(self):
        query = SimpleNamespace(
            data="admin_help:category:product",
            message=SimpleNamespace(
                chat_id=123, text="previous", caption=None,
                photo=None, video=None, document=None,
                edit_text=AsyncMock(), edit_caption=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=123),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query, effective_user=query.from_user)
        context = SimpleNamespace(application=self.app)
        with patch("bot.ADMIN_IDS", {123}):
            import asyncio
            asyncio.run(admin_help_center.help_callback(update, context))
        query.message.edit_text.assert_awaited_once()
        rendered = query.message.edit_text.await_args.args[0]
        self.assertIn("/district_addproduct", rendered)
        self.assertIn("HELP PRODUCT", rendered)
        buttons = query.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([row[0].text for row in buttons], [
            "KEMBALI KE HELP CENTER", "KEMBALI KE MENU UTAMA"
        ])

    def test_non_admin_callback_is_rejected_before_edit(self):
        query = SimpleNamespace(
            data="admin_help:home", message=SimpleNamespace(chat_id=99),
            from_user=SimpleNamespace(id=99), answer=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query, effective_user=query.from_user)
        context = SimpleNamespace(application=self.app)
        with patch("bot.ADMIN_IDS", {123}):
            import asyncio
            asyncio.run(admin_help_center.help_callback(update, context))
        query.answer.assert_awaited_once()
        self.assertTrue(query.answer.await_args.kwargs.get("show_alert"))


    def test_admin_help_refuses_group_to_prevent_command_leak(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123),
            effective_chat=SimpleNamespace(type="group"),
            effective_message=message,
        )
        context = SimpleNamespace(application=self.app)
        with patch("bot.ADMIN_IDS", {123}):
            import asyncio
            asyncio.run(admin_help_center.admin_help(update, context))
        message.reply_text.assert_awaited_once()
        self.assertIn("chat pribadi", message.reply_text.await_args.args[0])

    def test_admin_help_page_navigation_supports_photo_caption(self):
        query = SimpleNamespace(
            data="admin_help:category:banner",
            message=SimpleNamespace(
                chat_id=123, text=None, caption="previous caption",
                photo=[object()], video=None, document=None,
                edit_text=AsyncMock(), edit_caption=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=123),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query, effective_user=query.from_user)
        context = SimpleNamespace(application=self.app)
        with patch("bot.ADMIN_IDS", {123}):
            import asyncio
            asyncio.run(admin_help_center.help_callback(update, context))
        query.message.edit_caption.assert_awaited_once()
        query.message.edit_text.assert_not_awaited()
        self.assertIn("/setbanner", query.message.edit_caption.await_args.kwargs["caption"])

    def test_long_help_page_replaces_photo_instead_of_exceeding_caption_limit(self):
        message = SimpleNamespace(
            chat_id=123, text=None, caption="banner caption", photo=[object()],
            video=None, document=None,
            edit_caption=AsyncMock(), reply_text=AsyncMock(return_value="sent"),
            delete=AsyncMock(),
        )
        query = SimpleNamespace(message=message)
        import asyncio
        result = asyncio.run(admin_help_center._edit_or_send(
            query, "x" * 1100, None
        ))
        self.assertEqual(result, "sent")
        message.edit_caption.assert_not_awaited()
        message.reply_text.assert_awaited_once()
        message.delete.assert_awaited_once()
