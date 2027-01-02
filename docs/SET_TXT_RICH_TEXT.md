# SET TXT Rich Text Editor

All templates managed by SET TXT use the same Telegram-native rich-text input flow.

## Edit a template

1. Open the bot's private chat as an authorized admin.
2. Send `/settxt` and select the template.
3. Select **EDIT TEXT**.
4. Send one Telegram message containing the desired article. Apply formatting in Telegram itself (bold, italic, underline, strikethrough, spoiler, code, quote, and hyperlinks). The bot reads Telegram message entities; do not type HTML tags.
5. Review the preview. Select **SAVE** to apply it or **CANCEL** to discard it.

Changes are stored in SQLite and are used by subsequent template sends without restarting the bot.

## Supported content

- Telegram formatting entities, links, mentions, code blocks, and blockquotes.
- Telegram Premium custom emoji entities, including their original `custom_emoji_id`.
- Plain paragraphs, headings represented with Telegram formatting, and bullet/numbered text.
- Markdown pipe tables, rendered as Unicode bordered tables because Telegram messages do not support native HTML tables. Premium emoji in table cells use their Unicode fallback; premium emoji elsewhere in the same article retain their custom entity.
- Existing HTML templates and legacy plain-text settings remain readable.

Example table input:

```text
| Item | Price | Status |
| --- | --- | --- |
| VIP 30D | Rp10.000 | Available |
| VIP 90D | Rp25.000 | Available |
```

## Premium custom emoji eligibility

Premium custom emoji in message bodies are opt-in to avoid Telegram API failures on bots/accounts that are not eligible to send them.

Set this hosting environment variable to `1` after confirming the bot meets Telegram's custom-emoji sending requirements:

```env
SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI=1
```

If it is unset or `0`, the original Unicode glyph is retained as a safe fallback. If the variable is unset, the existing `SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS` setting is used as a fallback.

## Persistence and reset

The rendered HTML and original Telegram entity metadata are stored in separate `settings` keys (`txt_<template>` and `txt_entities_<template>`). No schema migration is required because the existing settings table is reused.

The SET TXT reset menu supports resetting any individual template or all templates. Existing reset commands and old HTML configurations remain supported.
