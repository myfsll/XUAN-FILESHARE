"""Responsive, Telegram-safe bordered text tables.

Telegram has no HTML table support. Render complete Unicode box-drawing tables
inside HTML <pre>; measure grapheme-like clusters by terminal display width.
"""
import html
import unicodedata


def _is_variation(char):
    code = ord(char)
    return 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF


def _is_modifier(char):
    return 0x1F3FB <= ord(char) <= 0x1F3FF


def _is_regional(char):
    return 0x1F1E6 <= ord(char) <= 0x1F1FF


def _is_emoji(char):
    code = ord(char)
    return (0x1F000 <= code <= 0x1FAFF or 0x2600 <= code <= 0x27BF
            or code in {0x00A9, 0x00AE, 0x203C, 0x2049, 0x2122, 0x2139})


def _clusters(value):
    """Yield display clusters, keeping combining marks, flags and ZWJ emoji intact."""
    chars = list(str(value))
    index = 0
    while index < len(chars):
        cluster = chars[index]
        first = chars[index]
        index += 1
        if _is_regional(first) and index < len(chars) and _is_regional(chars[index]):
            cluster += chars[index]
            index += 1
        while index < len(chars):
            char = chars[index]
            if unicodedata.combining(char) or _is_variation(char) or _is_modifier(char):
                cluster += char
                index += 1
                continue
            if char == "\u200d" and index + 1 < len(chars):
                cluster += char + chars[index + 1]
                index += 2
                continue
            break
        yield cluster


def _cluster_width(cluster):
    if any(_is_emoji(char) or _is_regional(char) for char in cluster):
        return 2
    widths = [
        2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        for char in cluster
        if not unicodedata.combining(char) and not _is_variation(char)
        and char != "\u200d" and not _is_modifier(char)
    ]
    return max(widths, default=0)


def _width(value):
    return sum(_cluster_width(cluster) for cluster in _clusters(value))


def _wrap_line(value, width):
    result, current, used = [], "", 0
    for cluster in _clusters(value):
        size = _cluster_width(cluster)
        if current and used + size > width:
            result.append(current)
            current, used = "", 0
        if size > width:
            # A single wide glyph is kept intact rather than split.
            if current:
                result.append(current)
                current, used = "", 0
            result.append(cluster)
            continue
        current += cluster
        used += size
    if current or not result:
        result.append(current or "-")
    return result


def _clip_wrap(value, width):
    text = str(value if value not in (None, "") else "-")
    output = []
    for source_line in text.splitlines() or ["-"]:
        words = source_line.split()
        if not words:
            output.append("")
            continue
        current = ""
        for word in words:
            candidate = word if not current else current + " " + word
            if _width(candidate) <= width:
                current = candidate
                continue
            if current:
                output.append(current)
                current = ""
            if _width(word) <= width:
                current = word
            else:
                parts = _wrap_line(word, width)
                output.extend(parts[:-1])
                current = parts[-1]
        if current:
            output.append(current)
    return output or ["-"]


def build_table(headers, rows, *, max_width=38, min_cell_width=7):
    """Return a fully bordered, escaped HTML <pre> table."""
    headers = [str(item) for item in headers]
    if not headers:
        raise ValueError("table requires at least one header")
    if max_width < 12:
        raise ValueError("max_width must be at least 12")
    normalized = []
    for row in rows:
        values = list(row)
        values = values[:len(headers)] + ["-"] * max(0, len(headers) - len(values))
        normalized.append([str(v if v not in (None, "") else "-") for v in values])

    count = len(headers)
    available = max_width - (3 * count + 1)
    cell_min = max(1, min(int(min_cell_width), available // count))
    total_inner = max(count * cell_min, available)
    base, remainder = divmod(total_inner, count)
    widths = [base + (1 if index < remainder else 0) for index in range(count)]

    def border(left, middle, right):
        return left + middle.join("─" * (width + 2) for width in widths) + right

    def render_row(values):
        wrapped = [_clip_wrap(value, width) for value, width in zip(values, widths)]
        height = max(map(len, wrapped))
        output = []
        for line_index in range(height):
            cells = []
            for col, width in enumerate(widths):
                value = wrapped[col][line_index] if line_index < len(wrapped[col]) else ""
                padding = max(0, width - _width(value))
                cells.append(" " + value + " " * (padding + 1))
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
