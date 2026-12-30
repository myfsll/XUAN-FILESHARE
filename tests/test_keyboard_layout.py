import unittest

from telegram import InlineKeyboardButton

from keyboard_layout import (
    build_two_column_keyboard,
    build_two_column_keyboard_strict,
    build_single_column_keyboard,
    build_adaptive_keyboard,
    build_keyboard,
)


class CompactKeyboardLayoutTests(unittest.TestCase):
    def test_long_labels_are_isolated_from_short_pairs(self):
        buttons = [
            InlineKeyboardButton("SIN DISTRICT", callback_data="a"),
            InlineKeyboardButton("FILE SHARE", callback_data="b"),
            InlineKeyboardButton("HELP / CUSTOMER SERVICE", callback_data="c"),
            InlineKeyboardButton("LIST VIP", callback_data="d"),
            InlineKeyboardButton("BORONG VIP", callback_data="e"),
        ]
        rows = build_two_column_keyboard(buttons).inline_keyboard
        self.assertEqual([len(row) for row in rows], [2, 1, 2])
        self.assertEqual(rows[1][0].text, "HELP / CUSTOMER SERVICE")

    def test_strict_builder_remains_available_for_explicit_layouts(self):
        buttons = [InlineKeyboardButton("A", callback_data="a"),
                   InlineKeyboardButton("A VERY LONG BUTTON LABEL", callback_data="b")]
        self.assertEqual([len(row) for row in build_two_column_keyboard_strict(buttons).inline_keyboard], [2])

    def test_explicit_rows_expand_when_labels_are_long_or_crowded(self):
        buttons = [
            InlineKeyboardButton("CEK STATUS ORDER", callback_data="a"),
            InlineKeyboardButton("BATALKAN PESANAN DAN MENU TOKO", callback_data="b"),
        ]
        rows = build_keyboard([buttons]).inline_keyboard
        self.assertEqual([len(row) for row in rows], [1, 1])
        self.assertEqual(rows[0][0].callback_data, "a")
        self.assertEqual(rows[1][0].callback_data, "b")

    def test_short_explicit_pairs_are_preserved(self):
        buttons = [
            InlineKeyboardButton("BACK", callback_data="a"),
            InlineKeyboardButton("CANCEL", callback_data="b"),
        ]
        rows = build_keyboard([buttons]).inline_keyboard
        self.assertEqual([len(row) for row in rows], [2])

    def test_single_column_and_adaptive_layouts(self):
        buttons = [InlineKeyboardButton("SHORT", callback_data="a"),
                   InlineKeyboardButton("A LONGER LABEL THAT NEEDS ITS OWN ROW", callback_data="b"),
                   InlineKeyboardButton("NEXT", callback_data="c")]
        self.assertEqual([len(row) for row in build_single_column_keyboard(buttons).inline_keyboard], [1, 1, 1])
        self.assertEqual([len(row) for row in build_adaptive_keyboard(buttons).inline_keyboard], [1, 1, 1])


if __name__ == "__main__":
    unittest.main()
