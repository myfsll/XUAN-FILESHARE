import os
import tempfile
import unittest
from types import SimpleNamespace

import sin_fileshare_db as db
import sin_welcome
import sin_district
import sin_admin
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler


class WelcomeAndReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "welcome.sqlite3")
        db.init_db()
        sin_welcome.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_store_welcome_and_admin_handlers_register_without_network(self):
        app = (
            Application.builder()
            .token("123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN")
            .job_queue(None)
            .build()
        )
        sin_district.register(app)
        sin_welcome.register(app)
        sin_admin.register(app)
        import sin_banners
        sin_banners.register(app)
        handlers = [
            handler
            for group_handlers in app.handlers.values()
            for handler in group_handlers
        ]
        self.assertTrue(any(isinstance(h, CallbackQueryHandler) for h in handlers))
        self.assertTrue(any(isinstance(h, MessageHandler) for h in handlers))
        commands = {
            command
            for handler in handlers
            if isinstance(handler, CommandHandler)
            for command in handler.commands
        }
        self.assertIn("district", commands)
        self.assertIn("reports", commands)
        self.assertIn("district_retry", commands)
        for command in ("setbanner", "bannerlist", "deletebanner", "setproductbanner",
                        "deleteproductbanner", "productbanners"):
            self.assertIn(command, commands)

    def test_welcome_buttons_have_required_official_styles(self):
        rows = sin_welcome.welcome_keyboard().inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 1])
        buttons = [button for row in rows for button in row]
        self.assertEqual([button.text for button in buttons], [
            "[ SIN DISTRICT ]", "[ FILE SHARE ]", "[ REPORT BUG/CS ]"
        ])
        self.assertEqual([button.style for button in buttons], [
            "success", "success", "success"
        ])
        self.assertEqual([len(row) for row in rows], [2, 1])

    def test_banner_file_ids_persist_and_can_be_replaced_or_deleted(self):
        import sin_banners
        sin_banners.init_db()
        sin_banners.save_banner("welcome", "telegram-file-1", 123)
        self.assertEqual(sin_banners.get_banner("welcome"), "telegram-file-1")
        sin_banners.save_banner("welcome", "telegram-file-2", 456)
        self.assertEqual(sin_banners.get_banner("welcome"), "telegram-file-2")
        self.assertEqual(sin_banners.list_banners()[0]["updated_by"], 456)
        self.assertTrue(sin_banners.delete_banner("welcome"))
        self.assertIsNone(sin_banners.get_banner("welcome"))

    def test_product_banner_is_scoped_by_database_product_id(self):
        import sin_banners
        sin_banners.save_banner("product", "sample-a", 123, product_id=99)
        sin_banners.save_banner("product", "sample-b", 123, product_id=100)
        self.assertEqual(sin_banners.get_banner("product", 99), "sample-a")
        self.assertEqual(sin_banners.get_banner("product", 100), "sample-b")

    def test_report_is_persisted_with_identity_and_category(self):
        user = SimpleNamespace(
            id=123456, username="buyer_test", first_name="Buyer"
        )
        report_id, created_at = sin_welcome._save_report(
            user, "Bug pada bot", "Tombol menu tidak merespons."
        )
        with db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM sin_reports WHERE report_id=?", (report_id,)
            ).fetchone()
        self.assertEqual(row["user_id"], 123456)
        self.assertEqual(row["username"], "buyer_test")
        self.assertEqual(row["first_name"], "Buyer")
        self.assertEqual(row["category"], "Bug pada bot")
        self.assertEqual(row["report_text"], "Tombol menu tidak merespons.")
        self.assertTrue(created_at)


if __name__ == "__main__":
    unittest.main()
