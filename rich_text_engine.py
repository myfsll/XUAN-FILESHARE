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


def entities_json(entities):
    return json.dumps(serialize_entities(entities), ensure_ascii=False, separators=(",", ":"))
