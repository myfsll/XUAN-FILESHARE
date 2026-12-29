import os
import tempfile
import unittest

import sin_fileshare_db as db
import sin_welcome
import sin_district
import sin_admin
from telegram.ext import Application, CallbackQueryHandler, CommandHandler


class LegacyWelcomeCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "welcome.sqlite3")
        db.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_legacy_welcome_redirect_is_registered(self):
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
        legacy = [
            handler for handler in handlers
            if isinstance(handler, CallbackQueryHandler)
            and getattr(handler, "pattern", None)
        ]
        self.assertTrue(any("welcome:" in str(handler.pattern) for handler in legacy))
        commands = {
            command
            for handler in handlers
            if isinstance(handler, CommandHandler)
            for command in handler.commands
        }
        self.assertIn("district", commands)
        self.assertIn("district_retry", commands)
        self.assertNotIn("reports", commands)
        self.assertIn("setwelcome", commands)
        self.assertIn("getwelcome", commands)
        self.assertIn("resetwelcome", commands)
        for command in ("setbanner", "bannerlist", "deletebanner", "setproductbanner",
                        "deleteproductbanner", "productbanners"):
            self.assertIn(command, commands)

    def test_welcome_module_exposes_no_new_menu_or_report_workflow(self):
        self.assertFalse(hasattr(sin_welcome, "welcome_keyboard"))
        self.assertFalse(hasattr(sin_welcome, "report_callback"))
        self.assertFalse(hasattr(sin_welcome, "receive_report"))

    def test_product_banner_is_scoped_by_database_product_id(self):
        import sin_banners
        sin_banners.save_banner("product", "sample-a", 123, product_id=99)
        sin_banners.save_banner("product", "sample-b", 123, product_id=100)
        self.assertEqual(sin_banners.get_banner("product", 99), "sample-a")
        self.assertEqual(sin_banners.get_banner("product", 100), "sample-b")


if __name__ == "__main__":
    unittest.main()
