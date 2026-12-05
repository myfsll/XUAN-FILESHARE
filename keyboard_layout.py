"""Shared inline-keyboard layout helpers.

Telegram determines button width from label text and client width; these helpers
only arrange buttons into rows and never inject padding or fixed-width styling.
"""
from telegram import InlineKeyboardMarkup


def build_two_column_keyboard(buttons):
    """Arrange buttons into rows of at most two, preserving input order."""
    items = list(buttons)
    return InlineKeyboardMarkup([items[i:i + 2] for i in range(0, len(items), 2)])


def build_single_column_keyboard(buttons):
    """Arrange each button on its own row."""
    return InlineKeyboardMarkup([[button] for button in buttons])
