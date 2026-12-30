"""Responsive, Telegram-safe bordered text tables.

Telegram does not support HTML <table>; this renderer uses Unicode box drawing
inside <pre>, with display-width-aware wrapping and escaped dynamic content.
"""
import html
import unicodedata


def _width(value):
    total = 0
    for char in str(value):
        if unicodedata.combining(char):
            continue
        east = unicodedata.east_asian_width(char)
        total += 2 if east in ("W", "F") else 1
    return total


def _clip_wrap(value, width):
    text = str(value if value not in (None, "") else "-")
    words = text.split()
    lines, current = [], ""
    for word in words or ["-"]:
        if _width(word) > width:
            if current:
                lines.append(current)
                current = ""
            part = ""
            for char in word:
                if _width(part + char) > width:
                    lines.append(part)
                    part = char
                else:
                    part += char
            current = part
        elif not current:
            current = word
        elif _width(current + " " + word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or ["-"]


def build_table(headers, rows, *, max_width=38, min_cell_width=7):
    """Return an escaped HTML <pre> table with visible borders.

    Headers define columns. Rows may contain strings, numbers, or None.
    The first column is label-oriented; remaining space is distributed evenly.
    """
    headers = [str(item) for item in headers]
    if not headers:
        raise ValueError("table requires at least one header")
    normalized = []
    for row in rows:
        values = list(row)
        values = values[:len(headers)] + ["-"] * max(0, len(headers) - len(values))
        normalized.append([str(v if v not in (None, "") else "-") for v in values])
    count = len(headers)
    # A compact table width avoids horizontal overflow on phone screens.
    total_inner = max(count * min_cell_width, max_width - (count + 1) * 3)
    base = total_inner // count
    widths = [base] * count
    widths[-1] += total_inner - sum(widths)
    widths = [max(min_cell_width, w) for w in widths]

    def border(left, middle, right):
        return left + middle.join("─" * (w + 2) for w in widths) + right

    def render_row(values):
        wrapped = [_clip_wrap(value, width) for value, width in zip(values, widths)]
        height = max(map(len, wrapped))
        output = []
        for line_index in range(height):
            cells = []
            for col, width in enumerate(widths):
                value = wrapped[col][line_index] if line_index < len(wrapped[col]) else ""
                cells.append(" " + value + " " * max(0, width - _width(value) + 1))
            output.append("│" + "│".join(cells) + "│")
        return output

    lines = [border("┌", "┬", "┐")]
    lines.extend(render_row(headers))
    lines.append(border("╞", "╪", "╡"))
    if normalized:
        for index, row in enumerate(normalized):
            lines.extend(render_row(row))
            if index != len(normalized) - 1:
                lines.append(border("├", "┼", "┤"))
    else:
        lines.extend(render_row(["Tidak ada data"] + [""] * (count - 1)))
    lines.append(border("└", "┴", "┘"))
    return "<pre>" + html.escape("\n".join(lines)) + "</pre>"


def build_two_column_table(left_header, right_header, rows, **kwargs):
    return build_table([left_header, right_header], rows, **kwargs)
