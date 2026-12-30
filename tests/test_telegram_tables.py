import html
import unittest

from telegram_tables import build_table, build_two_column_table


class TelegramTableTests(unittest.TestCase):
    def test_bordered_header_and_rows(self):
        rendered = build_two_column_table("LABEL", "VALUE", [("Price", "Rp100.000")])
        plain = html.unescape(rendered.removeprefix("<pre>").removesuffix("</pre>"))
        self.assertIn("┌", plain)
        self.assertIn("╞", plain)
        self.assertIn("└", plain)
        self.assertIn("LABEL", plain)
        self.assertIn("Rp100.000", plain)

    def test_long_text_wraps_inside_borders(self):
        rendered = build_two_column_table(
            "INFORMASI", "DETAIL",
            [("Deskripsi", "Nama produk dengan deskripsi sangat panjang " * 4)],
            max_width=32,
        )
        plain = html.unescape(rendered[5:-6])
        self.assertGreater(plain.count("\n"), 3)
        self.assertTrue(all(line.startswith(("┌", "│", "╞", "├", "└")) for line in plain.splitlines()))

    def test_empty_values_and_empty_rows(self):
        rendered = build_table(["A", "B"], [(None, ""),])
        self.assertIn("-", html.unescape(rendered))
        empty = build_table(["A", "B"], [])
        self.assertIn("Tidak ada data", html.unescape(empty))

    def test_dynamic_rows_and_escaped_html(self):
        rendered = build_table(["ID", "NAME"], [(7, "<VIP & user>")])
        self.assertIn("&lt;VIP &amp; user&gt;", rendered)
        self.assertNotIn("<VIP", rendered)

    def test_requires_header(self):
        with self.assertRaises(ValueError):
            build_table([], [])


if __name__ == "__main__":
    unittest.main()
