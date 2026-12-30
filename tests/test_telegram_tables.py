import html
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from telegram_tables import build_table, build_two_column_table, _width
import set_txt
import sin_admin


class TelegramTableTests(unittest.TestCase):
    def _plain(self, rendered):
        self.assertTrue(rendered.startswith("<pre>"))
        self.assertTrue(rendered.endswith("</pre>"))
        return html.unescape(rendered[5:-6])

    def test_two_column_table_has_complete_borders_and_separators(self):
        plain = self._plain(build_two_column_table(
            "LABEL", "VALUE", [("Price", "Rp100.000"), ("Status", "ACTIVE")]
        ))
        self.assertTrue(plain.startswith("┌"))
        self.assertTrue(plain.endswith("┘"))
        self.assertIn("┬", plain.splitlines()[0])
        self.assertIn("╞", plain)
        self.assertIn("├", plain)
        self.assertIn("│", plain)
        self.assertIn("┴", plain)

    def test_every_rendered_line_has_equal_display_width(self):
        plain = self._plain(build_two_column_table(
            "INFORMASI", "DETAIL",
            [("Nama", "Pengguna dengan nama sangat panjang yang harus dibungkus"),
             ("Emoji", "👩🏽‍💻 🇮🇩 🛍️"), ("Harga", "Rp999.999.999")],
            max_width=38,
        ))
        widths = [_width(line) for line in plain.splitlines()]
        self.assertTrue(widths)
        self.assertEqual(len(set(widths)), 1, widths)

    def test_long_unbroken_unicode_text_does_not_break_border_alignment(self):
        plain = self._plain(build_table(
            ["A", "B"], [("Deskripsi", "👨‍👩‍👧‍👦" * 12)],
            max_width=34,
        ))
        widths = [_width(line) for line in plain.splitlines()]
        self.assertEqual(len(set(widths)), 1, widths)
        self.assertTrue(all(line.startswith(("┌", "│", "╞", "├", "└")) for line in plain.splitlines()))

    def test_empty_values_and_empty_rows(self):
        rendered = build_table(["A", "B"], [(None, "")])
        self.assertIn("-", self._plain(rendered))
        self.assertIn("Tidak ada data", self._plain(build_table(["A", "B"], [])))

    def test_dynamic_values_are_html_escaped_inside_pre(self):
        rendered = build_table(["ID", "NAME"], [(7, "<VIP & user>")])
        self.assertIn("&lt;VIP &amp; user&gt;", rendered)
        self.assertNotIn("<VIP", rendered)

    def test_many_columns_remain_within_mobile_width(self):
        plain = self._plain(build_table(
            ["ID", "STATUS", "TARGET", "OK", "FAIL", "TIME"],
            [(1, "COMPLETED", 1200, 1198, 2, "2026-12-31")],
            max_width=38,
        ))
        self.assertEqual(len({_width(line) for line in plain.splitlines()}), 1)
        self.assertLessEqual(_width(plain.splitlines()[0]), 38)

    def test_default_welcome_uses_bordered_table_and_keeps_placeholders(self):
        user = SimpleNamespace(id=12345, first_name="Ayu", last_name="", username="ayu")
        with patch.object(set_txt, "get_text", return_value=set_txt.DEFAULTS["welcome"]):
            rendered = set_txt.render_text("welcome", user=user, context={
                "vip_count": 3, "cashback_balance": "12.500"
            })
        plain = self._plain(rendered.split("<pre>", 1)[1].join(["<pre>", ""])) if False else rendered
        self.assertIn("Halo, Ayu!", rendered)
        self.assertIn("┌", rendered)
        self.assertIn("│", rendered)
        self.assertIn("12345", rendered)
        self.assertIn("3 VIP", rendered)
        self.assertIn("Rp12.500", rendered)

    def test_broadcast_report_uses_two_column_table(self):
        rendered = sin_admin._broadcast_report_text(91, 100, 96, 3, 1, "partial")
        self.assertIn("<pre>", rendered)
        self.assertIn("Broadcast ID", rendered)
        self.assertIn("Total Target", rendered)
        self.assertIn("Dilewati", rendered)
        self.assertIn("PARTIAL", rendered)
        plain = html.unescape(rendered.split("<pre>", 1)[1].split("</pre>", 1)[0])
        self.assertTrue(plain.startswith("┌"))
        self.assertTrue(plain.endswith("┘"))


if __name__ == "__main__":
    unittest.main()
