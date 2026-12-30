import os
import tempfile
import unittest

import sin_fileshare_db as db
import sin_district as district
import sin_product_admin as products


class ProductManagementDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "products.sqlite3")
        db.init_db()
        district.init_db()
        products.init_db()
        self.product_id = district.add_product(
            "VIP TEST", "Original description", 10000, "-100123456789", -1
        )

    def tearDown(self):
        db.DB_PATH = self.original_path
        self.tmp.cleanup()

    def test_soft_delete_keeps_product_and_order_history(self):
        order = district.create_order(12345, {str(self.product_id): 1})
        before, after = products.deactivate_product(self.product_id, 9001)
        self.assertEqual(before["active"], 1)
        self.assertEqual(after["active"], 0)
        self.assertEqual(district.get_product(self.product_id)["active"], 0)
        self.assertEqual(district.list_products(active_only=True), [])
        historical = district.get_order(order["order_ref"])
        self.assertEqual(len(historical["items"]), 1)
        self.assertEqual(historical["items"][0]["product_name"], "VIP TEST")
        self.assertEqual(historical["items"][0]["unit_price"], 10000)

    def test_price_update_does_not_rewrite_existing_order_snapshot(self):
        order = district.create_order(12345, {str(self.product_id): 1})
        products.update_product_fields(self.product_id, {"price": 25000}, 9001)
        self.assertEqual(district.get_product(self.product_id)["price"], 25000)
        historical = district.get_order(order["order_ref"])
        self.assertEqual(historical["items"][0]["unit_price"], 10000)
        self.assertEqual(historical["total"], 10000)

    def test_product_id_is_stable_when_name_and_description_change(self):
        original_id = self.product_id
        products.update_product_fields(
            original_id, {"name": "VIP RENAMED", "description": "New description"}, 9001
        )
        changed = district.get_product(original_id)
        self.assertEqual(changed["product_id"], original_id)
        self.assertEqual(changed["name"], "VIP RENAMED")
        self.assertEqual(changed["description"], "New description")

    def test_duplicate_name_and_invalid_price_are_rejected(self):
        district.add_product("VIP OTHER", "desc", 20000, "-100123456789", -1)
        with self.assertRaisesRegex(ValueError, "Nama produk sudah digunakan"):
            products.update_product_fields(self.product_id, {"name": "VIP OTHER"}, 9001)
        with self.assertRaisesRegex(ValueError, "lebih besar dari nol"):
            products.update_product_fields(self.product_id, {"price": 0}, 9001)

    def test_double_soft_delete_is_rejected_and_audit_is_written(self):
        products.deactivate_product(self.product_id, 9001)
        with self.assertRaisesRegex(ValueError, "sudah berstatus INACTIVE"):
            products.deactivate_product(self.product_id, 9001)
        with db.connection() as conn:
            rows = conn.execute(
                "SELECT admin_id,action,product_id,success FROM district_product_audit ORDER BY audit_id"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["admin_id"], 9001)
        self.assertEqual(rows[0]["action"], "soft_delete")
        self.assertEqual(rows[0]["product_id"], self.product_id)
        self.assertEqual(rows[0]["success"], 1)



class ProductSessionSecurityTests(unittest.TestCase):
    def test_session_is_bound_to_admin_action_and_product(self):
        from types import SimpleNamespace
        context = SimpleNamespace(user_data={})
        token = products._session(context, 42, "delete")
        self.assertIsNotNone(products._valid_session(context, token, 42, "delete"))
        self.assertIsNone(products._valid_session(context, token, 42, "change"))
        self.assertIsNone(products._valid_session(context, token, 43, "delete"))
        self.assertIsNone(products._valid_session(context, "other-token", 42, "delete"))


class ProductCommandRegistrationTests(unittest.TestCase):
    def test_product_commands_and_aliases_are_registered(self):
        from telegram.ext import Application, CommandHandler, CallbackQueryHandler
        original_path = db.DB_PATH
        with tempfile.TemporaryDirectory() as folder:
            try:
                db.DB_PATH = os.path.join(folder, "registration.sqlite3")
                db.init_db()
                app = (
                    Application.builder()
                    .token("123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN")
                    .job_queue(None)
                    .build()
                )
                district.register(app)
                products.register(app)
                commands = {
                    command
                    for handlers in app.handlers.values()
                    for handler in handlers
                    if isinstance(handler, CommandHandler)
                    for command in handler.commands
                }
                self.assertTrue({"district_addproduct", "addproduct", "deleteproduct",
                                 "changeproduct", "productid", "products"}.issubset(commands))
                self.assertTrue(any(
                    isinstance(handler, CallbackQueryHandler)
                    and handler.pattern
                    and handler.pattern.match("product_admin:cancel:token")
                    for handlers in app.handlers.values() for handler in handlers
                ))
            finally:
                db.DB_PATH = original_path




class ProductManagementCommandGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_private_guard_authorizes_admin_and_denies_others(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import bot

        admin_message = SimpleNamespace(reply_text=AsyncMock())
        admin_update = SimpleNamespace(
            effective_user=SimpleNamespace(id=9001),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=admin_message,
        )
        with patch.object(bot, "ADMIN_IDS", {9001}):
            self.assertTrue(await products._guard_admin_private(admin_update))

        denied_message = SimpleNamespace(reply_text=AsyncMock())
        denied_update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1234),
            effective_chat=SimpleNamespace(type="private"),
            effective_message=denied_message,
        )
        with patch.object(bot, "ADMIN_IDS", {9001}):
            self.assertFalse(await products._guard_admin_private(denied_update))
        denied_message.reply_text.assert_awaited_once()

    async def test_admin_product_guard_rejects_group_chat(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import bot

        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=9001),
            effective_chat=SimpleNamespace(type="group"),
            effective_message=message,
        )
        with patch.object(bot, "ADMIN_IDS", {9001}):
            self.assertFalse(await products._guard_admin_private(update))
        message.reply_text.assert_awaited_once()


class ProductManagementCallbackFlowTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "callback.sqlite3")
        db.init_db()
        district.init_db()
        products.init_db()
        self.product_id = district.add_product(
            "VIP CALLBACK", "Callback test", 10000, "-100123456789", -1
        )

    def tearDown(self):
        db.DB_PATH = self.original_path
        self.tmp.cleanup()

    def test_change_menu_back_callback_accepts_change_session(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import bot

        token = products._session(
            SimpleNamespace(user_data={}), self.product_id, "change"
        )
        context = SimpleNamespace(user_data={
            products.SESSION_KEY: {
                "token": token,
                "product_id": self.product_id,
                "action": "change",
                "created_at": products.time.time(),
            }
        })
        user = SimpleNamespace(id=9001)
        query = SimpleNamespace(
            data=f"product_admin:view:{self.product_id}:{token}:0",
            from_user=user,
            message=SimpleNamespace(chat_id=9001),
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query, effective_user=user)
        with patch.object(bot, "ADMIN_IDS", {9001}):
            asyncio.run(products.product_callback(update, context))
        query.answer.assert_awaited_once()
        query.edit_message_text.assert_awaited_once()


class ProductManagementSessionExpiryTests(unittest.TestCase):
    def test_expired_session_is_rejected_and_cleared(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        context = SimpleNamespace(user_data={})
        with patch.object(products.time, "time", return_value=1000):
            token = products._session(context, 42, "delete")
        with patch.object(products.time, "time", return_value=1901):
            self.assertIsNone(products._valid_session(context, token, 42, "delete"))
        self.assertNotIn(products.SESSION_KEY, context.user_data)



class ProductManagementTelegramWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "telegram-workflow.sqlite3")
        db.init_db()
        district.init_db()
        products.init_db()
        self.product_id = district.add_product(
            "VIP WORKFLOW", "Original description", 10000, "-100123456789", -1
        )

    def tearDown(self):
        db.DB_PATH = self.original_path
        self.tmp.cleanup()

    def _message_update(self, user_id, message):
        from types import SimpleNamespace
        user = SimpleNamespace(id=user_id)
        chat = SimpleNamespace(type="private")
        return SimpleNamespace(
            effective_user=user, effective_chat=chat, effective_message=message,
        )

    def _callback_update(self, user_id, callback_data):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        user = SimpleNamespace(id=user_id)
        query_message = SimpleNamespace(chat_id=user_id)
        query = SimpleNamespace(
            data=callback_data, from_user=user, message=query_message,
            answer=AsyncMock(), edit_message_text=AsyncMock(),
        )
        return SimpleNamespace(
            callback_query=query, effective_user=user,
            effective_chat=SimpleNamespace(type="private"),
            effective_message=query_message,
        ), query

    async def test_delete_command_confirmation_archives_product_and_preserves_order(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import bot

        order = district.create_order(9001, {str(self.product_id): 1})
        message = SimpleNamespace(reply_text=AsyncMock())
        update = self._message_update(9001, message)
        context = SimpleNamespace(args=[str(self.product_id)], user_data={})
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.deleteproduct_command(update, context)
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        confirm = markup.inline_keyboard[0][0].callback_data
        callback_update, query = self._callback_update(9001, confirm)
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.product_callback(callback_update, context)

        self.assertEqual(district.get_product(self.product_id)["active"], 0)
        self.assertEqual(district.list_products(active_only=True), [])
        historical = district.get_order(order["order_ref"])
        self.assertEqual(historical["items"][0]["product_name"], "VIP WORKFLOW")
        self.assertEqual(historical["items"][0]["unit_price"], 10000)
        query.answer.assert_awaited_once()
        query.edit_message_text.assert_awaited_once()

    async def test_change_price_command_input_confirmation_and_persistence(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import bot

        order = district.create_order(9001, {str(self.product_id): 1})
        message = SimpleNamespace(reply_text=AsyncMock())
        update = self._message_update(9001, message)
        context = SimpleNamespace(args=[str(self.product_id)], user_data={})
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.changeproduct_command(update, context)

        menu = message.reply_text.await_args.kwargs["reply_markup"]
        price_button = next(
            button for row in menu.inline_keyboard for button in row
            if button.text == "CHANGE PRICE"
        )
        callback_update, query = self._callback_update(9001, price_button.callback_data)
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.product_callback(callback_update, context)

        input_message = SimpleNamespace(text="25000", reply_text=AsyncMock())
        input_update = self._message_update(9001, input_message)
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.receive_product_field(input_update, context)

        confirmation = input_message.reply_text.await_args.kwargs["reply_markup"]
        apply_data = confirmation.inline_keyboard[0][0].callback_data
        apply_update, apply_query = self._callback_update(9001, apply_data)
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.product_callback(apply_update, context)

        self.assertEqual(district.get_product(self.product_id)["price"], 25000)
        historical = district.get_order(order["order_ref"])
        self.assertEqual(historical["items"][0]["unit_price"], 10000)
        self.assertEqual(historical["total"], 10000)
        apply_query.edit_message_text.assert_awaited_once()

        # A new database connection reads the committed value.
        self.assertEqual(district.get_product(self.product_id)["price"], 25000)

    async def test_productid_list_and_detail_commands_read_database(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import bot

        message = SimpleNamespace(reply_text=AsyncMock())
        update = self._message_update(9001, message)
        context = SimpleNamespace(args=[], user_data={})
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.productid_command(update, context)
        listing = message.reply_text.await_args.args[0]
        self.assertIn("PRODUCT DATABASE", listing)
        self.assertIn(str(self.product_id), listing)

        detail_message = SimpleNamespace(reply_text=AsyncMock())
        detail_update = self._message_update(9001, detail_message)
        detail_context = SimpleNamespace(args=[str(self.product_id)], user_data={})
        with patch.object(bot, "ADMIN_IDS", {9001}):
            await products.productid_command(detail_update, detail_context)
        detail = detail_message.reply_text.await_args.args[0]
        self.assertIn("VIP WORKFLOW", detail)
        self.assertIn("Original", detail)
        self.assertIn("description", detail)
        self.assertIn("ACTIVE", detail)


if __name__ == "__main__":
    unittest.main()
