import os
import tempfile
import unittest
from types import SimpleNamespace

import sin_fileshare_db as db
import sin_welcome


class WelcomeAndReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "welcome.sqlite3")
        db.init_db()
        sin_welcome.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_welcome_buttons_have_required_official_styles(self):
        rows = sin_welcome.welcome_keyboard().inline_keyboard
        self.assertEqual([row[0].text for row in rows], [
            "SIN DISTRICT", "FILE SHARE", "REPORT BUG/CS"
        ])
        self.assertEqual([row[0].style for row in rows], [
            "primary", "primary", "danger"
        ])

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
