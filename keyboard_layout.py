"""Shared compact inline-keyboard layout helpers.

Telegram sizes buttons from their text and the client layout; the Bot API has no
pixel/percentage width property. Keep labels concise and adapt row composition.
"""
from telegram import InlineKeyboardMarkup

DEFAULT_TWO_COLUMN_LABEL_LIMIT = 20


def build_two_column_keyboard(buttons):
    """Pack short labels in pairs; long labels receive their own full row."""
    items = list(buttons)
    rows = []
    pending = []
    for button in items:
        label = str(getattr(button, "text", ""))
        if len(label) > DEFAULT_TWO_COLUMN_LABEL_LIMIT:
            if pending:
                rows.append(pending)
                pending = []
            rows.append([button])
            continue
        pending.append(button)
        if len(pending) == 2:
            rows.append(pending)
            pending = []
    if pending:
        rows.append(pending)
    return InlineKeyboardMarkup(rows)


def build_two_column_keyboard_strict(buttons):
    """Strict two-column packing for call sites that explicitly need it."""
    items = list(buttons)
    return InlineKeyboardMarkup([items[i:i + 2] for i in range(0, len(items), 2)])


def build_single_column_keyboard(buttons):
    """Arrange each button on its own row."""
    return InlineKeyboardMarkup([[button] for button in buttons])


def build_adaptive_keyboard(buttons, max_label_length=DEFAULT_TWO_COLUMN_LABEL_LIMIT):
    """Pair short labels and isolate long or action-heavy labels."""
    rows = []
    pending = []
    for button in buttons:
        label = str(getattr(button, "text", ""))
        if len(label) > max_label_length:
            if pending:
                rows.append(pending)
                pending = []
            rows.append([button])
        else:
            pending.append(button)
            if len(pending) == 2:
                rows.append(pending)
                pending = []
    if pending:
        rows.append(pending)
    return InlineKeyboardMarkup(rows)


def build_keyboard(rows, max_label_length=DEFAULT_TWO_COLUMN_LABEL_LIMIT):
    """Keep explicit short pairs; give long or crowded labels their own rows."""
    normalized = []
    for row in rows:
        buttons = list(row)
        if not buttons:
            continue
        labels = [str(getattr(button, "text", "")) for button in buttons]
        if len(buttons) > 2 or any(len(label) > max_label_length for label in labels):
            normalized.extend([[button] for button in buttons])
        else:
            normalized.append(buttons)
    return InlineKeyboardMarkup(normalized)


def action(label, data, style="primary"):
    """Labels always carry meaning even when the client ignores button style."""
    from premium_emoji import PremiumInlineKeyboardButton
    if not 1 <= len(data.encode("utf-8")) <= 64:
        raise ValueError("Callback harus berukuran 1–64 byte.")
    return PremiumInlineKeyboardButton(label, callback_data=data, style=style)


def navigation(back=None, refresh=None):
    rows = []
    if back:
        rows.append(action("⬅️ Kembali", back))
    if refresh:
        rows.append(action("🔄 Refresh", refresh))
    rows.append(action("🏠 Home", "hub:home", "success"))
    return list(build_two_column_keyboard_strict(rows).inline_keyboard)


def pagination(page, pages, route):
    if pages <= 1:
        return []
    buttons = []
    if page:
        buttons.append(action("⬅️", route(page - 1)))
    buttons.append(action(f"{page + 1}/{pages}", route(page)))
    if page + 1 < pages:
        buttons.append(action("➡️", route(page + 1)))
    return [buttons]
