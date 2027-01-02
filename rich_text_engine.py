"""Telegram rich-text serialization for persistent SET TXT templates.

Telegram entity offsets are UTF-16 code units. Convert entities to Telegram's
HTML parse-mode representation so existing HTML send paths remain compatible.
"""
import html
import json
import os
import re


def _utf16_index_map(text):
    mapping = {0: 0}
    units = 0
    for index, char in enumerate(text):
        units += len(char.encode("utf-16-le")) // 2
        mapping[units] = index + 1
    return mapping


def serialize_entities(entities):
    result = []
    for entity in entities or ():
        if isinstance(entity, dict):
            item = dict(entity)
        else:
            item = {
                "type": entity.type,
                "offset": int(entity.offset),
                "length": int(entity.length),
            }
            for name in ("url", "language", "custom_emoji_id"):
                value = getattr(entity, name, None)
                if value is not None:
                    item[name] = str(value)
            user = getattr(entity, "user", None)
            if user is not None and getattr(user, "id", None) is not None:
                item["user_id"] = int(user.id)
        result.append(item)
    return result


def _entity_tag(entity, selected_text):
    kind = entity["type"]
    if kind == "bold":
        return "<b>", "</b>"
    if kind == "italic":
        return "<i>", "</i>"
    if kind == "underline":
        return "<u>", "</u>"
    if kind == "strikethrough":
        return "<s>", "</s>"
    if kind == "spoiler":
        return "<tg-spoiler>", "</tg-spoiler>"
    if kind == "code":
        return "<code>", "</code>"
    if kind == "pre":
        language = entity.get("language")
        if language:
            safe_language = html.escape(language, quote=True)
            return f'<pre><code class="language-{safe_language}">', "</code></pre>"
        return "<pre>", "</pre>"
    if kind == "blockquote":
        return "<blockquote>", "</blockquote>"
    if kind == "expandable_blockquote":
        return "<blockquote expandable>", "</blockquote>"
    if kind == "text_link" and entity.get("url"):
        url = html.escape(entity["url"], quote=True)
        return f'<a href="{url}">', "</a>"
    if kind == "text_mention" and entity.get("user_id"):
        return f'<a href="tg://user?id={int(entity["user_id"])}">', "</a>"
    if kind == "custom_emoji" and entity.get("custom_emoji_id"):
        enabled = os.getenv(
            "SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI",
            os.getenv("SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS", "0"),
        ).strip().lower() in {"1", "true", "yes", "on"}
        if not enabled:
            return None
        return f'<tg-emoji emoji-id="{html.escape(str(entity["custom_emoji_id"]), quote=True)}">', "</tg-emoji>"
    return None


def entities_to_html(text, entities):
    """Convert PTB MessageEntity objects into safe, nested Telegram HTML."""
    text = str(text or "")
    raw = serialize_entities(entities) if entities and not isinstance(entities[0], dict) else list(entities or ())
    if not raw:
        return html.escape(text).replace("\n", "\n")
    boundaries = _utf16_index_map(text)
    ranges = []
    for entity in raw:
        start = int(entity.get("offset", 0))
        end = start + int(entity.get("length", 0))
        if start not in boundaries or end not in boundaries or end <= start:
            continue
        start_index, end_index = boundaries[start], boundaries[end]
        tag = _entity_tag(entity, text[start_index:end_index])
        if tag:
            ranges.append((start_index, end_index, tag, entity))
    output = []
    previous = []
    for index, char in enumerate(text):
        active = [item for item in ranges if item[0] <= index < item[1]]
        active.sort(key=lambda item: (item[0], -item[1], item[3].get("type", "")))
        tags = [item[2] for item in active]
        common = 0
        while common < min(len(previous), len(tags)) and previous[common] == tags[common]:
            common += 1
        for _, closing in reversed(previous[common:]):
            output.append(closing)
        for opening, closing in tags[common:]:
            output.append(opening)
        output.append(html.escape(char))
        previous = tags
    for _, closing in reversed(previous):
        output.append(closing)
    return "".join(output)


def parse_pipe_table(text):
    """Convert a contiguous Markdown pipe table into Telegram-safe HTML <pre>."""
    from telegram_tables import build_table

    lines = str(text or "").splitlines()
    output = []
    index = 0
    while index < len(lines):
        if "|" not in lines[index]:
            output.append(html.escape(lines[index]))
            index += 1
            continue
        block = []
        while index < len(lines) and "|" in lines[index]:
            block.append(lines[index])
            index += 1
        rows = []
        for line in block:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if cells and all(re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells):
                continue
            rows.append(cells)
        if len(rows) >= 2:
            width = max(map(len, rows))
            normalized = [row + [""] * (width - len(row)) for row in rows]
            output.append(build_table(normalized[0], normalized[1:]))
        else:
            output.extend(html.escape(line) for line in block)
    return "\n".join(output)


def _utf16_units(value):
    return len(value.encode("utf-16-le")) // 2


def message_to_html(text, entities=()):
    """Preserve Telegram entities and render Markdown pipe tables in the same article.

    Entity-bearing table cells are left untouched rather than silently dropping
    custom emoji or formatting. Formatting elsewhere in the article is retained.
    """
    text = str(text or "")
    if not entities:
        return parse_pipe_table(text)
    raw = serialize_entities(entities) if not isinstance(entities[0], dict) else list(entities)
    lines = text.splitlines(keepends=True)
    blocks = []
    cursor = 0
    active_start = None
    active_lines = []
    for line in lines:
        is_table_line = "|" in line
        if is_table_line:
            if active_start is None:
                active_start = cursor
                active_lines = []
            active_lines.append(line)
        elif active_start is not None:
            if len(active_lines) >= 2:
                blocks.append((active_start, cursor, "".join(active_lines)))
            active_start = None
            active_lines = []
        cursor += len(line)
    if active_start is not None and len(active_lines) >= 2:
        blocks.append((active_start, len(text), "".join(active_lines)))
    if not blocks:
        return entities_to_html(text, raw)

    # Telegram custom emoji cannot be nested inside a preformatted table.
    # Keep its Unicode alternative in table cells, while preserving premium
    # entities elsewhere in the article. Other table-cell entities are retained
    # as source text rather than partially/incorrectly rewritten.
    for start, end, _ in blocks:
        start_units, end_units = _utf16_units(text[:start]), _utf16_units(text[:end])
        overlapping = [
            e for e in raw
            if int(e.get("offset", 0)) < end_units
            and int(e.get("offset", 0)) + int(e.get("length", 0)) > start_units
        ]
        if any(e.get("type") != "custom_emoji" for e in overlapping):
            return entities_to_html(text, raw)

    output = []
    cursor = 0
    for start, end, table_text in blocks:
        if start > cursor:
            prefix = text[cursor:start]
            base = _utf16_units(text[:cursor])
            local = []
            for entity in raw:
                e_start = int(entity.get("offset", 0))
                e_end = e_start + int(entity.get("length", 0))
                prefix_units = _utf16_units(prefix)
                if e_start >= base and e_end <= base + prefix_units:
                    item = dict(entity)
                    item["offset"] = e_start - base
                    local.append(item)
            output.append(entities_to_html(prefix, local))
        rendered = parse_pipe_table(table_text.rstrip("\n"))
        output.append(rendered + ("\\n" if table_text.endswith("\n") else ""))
        cursor = end
    if cursor < len(text):
        suffix = text[cursor:]
        base = _utf16_units(text[:cursor])
        suffix_units = _utf16_units(suffix)
        local = []
        for entity in raw:
            e_start = int(entity.get("offset", 0))
            e_end = e_start + int(entity.get("length", 0))
            if e_start >= base and e_end <= base + suffix_units:
                item = dict(entity)
                item["offset"] = e_start - base
                local.append(item)
        output.append(entities_to_html(suffix, local))
    return "".join(output)



def _rich_text_to_html(value):
    """Serialize Bot API RichText nodes, including custom emoji alternatives."""
    if value is None:
        return ""
    if isinstance(value, str):
        return html.escape(value)
    if isinstance(value, list):
        return "".join(_rich_text_to_html(item) for item in value)
    if not isinstance(value, dict):
        return html.escape(str(value))

    kind = str(value.get("type", ""))
    child = _rich_text_to_html(value.get("text", ""))
    tags = {
        "bold": ("<b>", "</b>"),
        "italic": ("<i>", "</i>"),
        "underline": ("<u>", "</u>"),
        "strikethrough": ("<s>", "</s>"),
        "spoiler": ("<tg-spoiler>", "</tg-spoiler>"),
        "code": ("<code>", "</code>"),
        "marked": ("<u>", "</u>"),
    }
    if kind in tags:
        opening, closing = tags[kind]
        return opening + child + closing
    if kind == "custom_emoji":
        alternative = html.escape(str(value.get("alternative_text", "🙂")))
        emoji_id = str(value.get("custom_emoji_id", ""))
        enabled = os.getenv(
            "SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI",
            os.getenv("SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS", "0"),
        ).strip().lower() in {"1", "true", "yes", "on"}
        if enabled and re.fullmatch(r"\d{5,30}", emoji_id):
            return f'<tg-emoji emoji-id="{emoji_id}">{alternative}</tg-emoji>'
        return alternative
    if kind == "url":
        url = html.escape(str(value.get("url", "")), quote=True)
        return f'<a href="{url}">{child}</a>' if url else child
    if kind == "email_address":
        address = html.escape(str(value.get("email_address", "")), quote=True)
        return f'<a href="mailto:{address}">{child}</a>' if address else child
    if kind == "text_mention":
        user = value.get("user") or {}
        user_id = user.get("id") if isinstance(user, dict) else None
        return f'<a href="tg://user?id={int(user_id)}">{child}</a>' if user_id else child
    if kind == "mathematical_expression":
        return "<code>" + html.escape(str(value.get("expression", ""))) + "</code>"
    # Other semantic rich-text nodes still retain their visible text.
    return child


def _rich_block_to_html(block):
    """Convert an incoming Telegram RichBlock to the legacy HTML template format."""
    if not isinstance(block, dict):
        return ""
    kind = str(block.get("type", ""))
    if kind == "table":
        from telegram_tables import build_table
        rows = []
        for row in block.get("cells", []) or []:
            rows.append([
                _rich_text_plain(cell.get("text", "")) if isinstance(cell, dict) else ""
                for cell in (row or [])
            ])
        if not rows:
            return ""
        width = max((len(row) for row in rows), default=0)
        if not width:
            return ""
        rows = [row + [""] * (width - len(row)) for row in rows]
        headers = rows[0]
        caption = _rich_text_to_html(block.get("caption"))
        # Keep template placeholders intact inside cells so render_text()
        # can substitute them later (e.g. {CASHBACK_BALANCE}).
        longest_token = max(
            (len(token) for row in rows for cell in row
             for token in re.findall(r"\{[A-Z0-9_]+\}|\S+", cell)),
            default=7,
        )
        table_width = min(100, max(38, longest_token * len(headers) + 3 * len(headers) + 1))
        table = build_table(headers, rows[1:], max_width=table_width)
        return (caption + "\n" if caption else "") + table + "\n\n"
    if kind in {"paragraph", "footer", "heading", "pre", "pullquote"}:
        content = _rich_text_to_html(block.get("text", ""))
        if kind == "heading":
            return "<b>" + content + "</b>\n\n"
        if kind == "footer":
            return "<i>" + content + "</i>\n\n"
        if kind == "pre":
            return "<pre>" + content + "</pre>\n\n"
        if kind == "pullquote":
            return "<blockquote>" + content + "</blockquote>\n\n"
        return content + "\n\n"
    if kind in {"blockquote", "expandable_blockquote", "details"}:
        children = "".join(_rich_block_to_html(item) for item in block.get("blocks", []) or [])
        if kind == "details":
            summary = _rich_text_to_html(block.get("summary"))
            return "<b>" + summary + "</b>\n" + children
        attribute = " expandable" if kind == "expandable_blockquote" else ""
        return f"<blockquote{attribute}>" + children.strip() + "</blockquote>\n\n"
    if kind == "list":
        items = []
        for item in block.get("items", []) or []:
            if not isinstance(item, dict):
                continue
            label = "☑" if item.get("has_checkbox") and item.get("is_checked") else (
                "☐" if item.get("has_checkbox") else "•"
            )
            body = "".join(_rich_block_to_html(child) for child in item.get("blocks", []) or [])
            items.append(label + " " + body.strip())
        return "\n".join(items) + "\n\n"
    if kind == "divider":
        return "────────────\n\n"
    if kind == "mathematical_expression":
        return "<code>" + html.escape(str(block.get("expression", ""))) + "</code>\n\n"
    # Rich media blocks are not text templates. Preserve any caption instead
    # of silently pretending the media itself can be represented as text.
    caption = block.get("caption")
    if isinstance(caption, dict):
        return _rich_text_to_html(caption.get("text", "")) + "\n\n"
    return ""


def _rich_text_plain(value):
    """Return the visible plain-text alternative for table cell layout."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_rich_text_plain(item) for item in value)
    if not isinstance(value, dict):
        return str(value)
    if value.get("type") == "custom_emoji":
        return str(value.get("alternative_text", "🙂"))
    if value.get("type") == "mathematical_expression":
        return str(value.get("expression", ""))
    return _rich_text_plain(value.get("text", ""))


def rich_message_to_html(payload):
    """Convert Telegram's structured Message.rich_message payload into HTML."""
    if not isinstance(payload, dict):
        raise ValueError("Struktur artikel Telegram tidak valid.")
    blocks = payload.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("Artikel Telegram tidak memiliki daftar blok yang valid.")
    rendered = "".join(_rich_block_to_html(block) for block in blocks).strip()
    if not rendered:
        raise ValueError("Artikel Telegram tidak berisi teks atau tabel yang dapat disimpan.")
    return rendered


def get_rich_message_payload(message):
    """Read Message.rich_message, including unknown fields retained by PTB api_kwargs."""
    payload = getattr(message, "rich_message", None)
    if isinstance(payload, dict):
        return payload
    extras = getattr(message, "api_kwargs", None)
    if isinstance(extras, dict):
        payload = extras.get("rich_message")
        if isinstance(payload, dict):
            return payload
    to_dict = getattr(message, "to_dict", None)
    if callable(to_dict):
        try:
            data = to_dict()
        except Exception:
            data = {}
        if isinstance(data, dict):
            payload = data.get("rich_message")
            if isinstance(payload, dict):
                return payload
            extras = data.get("api_kwargs")
            if isinstance(extras, dict) and isinstance(extras.get("rich_message"), dict):
                return extras["rich_message"]
    return None

def entities_json(entities):
    return json.dumps(serialize_entities(entities), ensure_ascii=False, separators=(",", ":"))


def clone_rich_message(payload):
    """Return a JSON-safe copy of Telegram's native RichMessage structure."""
    if not isinstance(payload, dict) or not isinstance(payload.get("blocks"), list):
        raise ValueError("Struktur Telegram Rich Message tidak valid.")
    import copy
    cloned = copy.deepcopy(payload)
    if len(cloned["blocks"]) > 500:
        raise ValueError("Artikel melebihi batas 500 blok Rich Message.")
    return cloned


def render_rich_message(payload, values):
    """Substitute template tokens recursively without flattening rich blocks or table cells."""
    rendered = clone_rich_message(payload)
    token = re.compile(r"\{([A-Za-z0-9_]+)\}")

    def replace(match):
        key = match[1]
        return str(values.get(key, "Tidak tersedia" if key.isupper() else match[0]))

    def units(text):
        return len(text.encode("utf-16-le")) // 2

    def adjust(text, entities):
        changes = []
        previous = offset = 0
        for match in token.finditer(text):
            start = offset + units(text[previous:match.start()])
            offset = start + units(match[0])
            previous = match.end()
            changes.append((start, offset, units(replace(match))))

        def mapped(pos, end=False):
            delta = 0
            for left, right, size in changes:
                if pos <= left:
                    break
                if pos < right:
                    return left + delta + (size if end else 0)
                delta += size - (right - left)
            return pos + delta

        for entity in entities:
            start = entity["offset"]
            stop = mapped(start + entity["length"], True)
            entity["offset"] = mapped(start)
            entity["length"] = stop - entity["offset"]
        entities[:] = [e for e in entities if e["length"]]

    def walk(value):
        if isinstance(value, str):
            return token.sub(replace, value)
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            for field, meta in (("text", "entities"), ("caption", "caption_entities")):
                if isinstance(value.get(field), str) and isinstance(value.get(meta), list):
                    adjust(value[field], value[meta])
            for key in value:
                if key not in {"entities", "caption_entities", "type", "custom_emoji_id", "file_id"}:
                    value[key] = walk(value[key])
        return value

    return walk(rendered)
