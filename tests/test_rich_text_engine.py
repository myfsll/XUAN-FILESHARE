import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from rich_text_engine import (entities_to_html, entities_json, message_to_html, serialize_entities, rich_message_to_html, get_rich_message_payload)


class RichTextEngineTests(unittest.TestCase):
    def test_utf16_offsets_preserve_custom_emoji_after_astral_character(self):
        entity = SimpleNamespace(
            type="custom_emoji", offset=2, length=2,
            custom_emoji_id="5368324170671202286", url=None, language=None, user=None,
        )
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI": "1"}):
            rendered = entities_to_html("😀👍!", [entity])
        self.assertEqual(
            rendered,
            "😀<tg-emoji emoji-id=\"5368324170671202286\">👍</tg-emoji>!",
        )

    def test_custom_emoji_falls_back_to_unicode_when_not_enabled(self):
        entity = {"type": "custom_emoji", "offset": 0, "length": 2,
                  "custom_emoji_id": "5368324170671202286"}
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI": "0"}):
            self.assertEqual(entities_to_html("👍", [entity]), "👍")

    def test_formatting_and_link_entities_are_preserved(self):
        entities = [
            {"type": "bold", "offset": 0, "length": 4},
            {"type": "text_link", "offset": 5, "length": 4, "url": "https://example.com"},
        ]
        rendered = entities_to_html("Bold link", entities)
        self.assertIn("<b>Bold</b>", rendered)
        self.assertIn('<a href="https://example.com">link</a>', rendered)

    def test_pre_language_and_blockquote_entities_are_rendered(self):
        entities = [
            {"type": "pre", "offset": 0, "length": 4, "language": "python"},
            {"type": "blockquote", "offset": 5, "length": 5},
        ]
        rendered = entities_to_html("code\nquote", entities)
        self.assertIn('<pre><code class="language-python">code</code></pre>', rendered)
        self.assertIn("<blockquote>quote</blockquote>", rendered)

    def test_entity_json_round_trip_accepts_dicts(self):
        data = [{"type": "custom_emoji", "offset": 0, "length": 2, "custom_emoji_id": "123456"}]
        self.assertEqual(json.loads(entities_json(data)), data)
        self.assertEqual(serialize_entities(data), data)

    def test_markdown_pipe_table_is_rendered_as_unicode_table(self):
        rendered = message_to_html("| Item | Price |\n| --- | --- |\n| VIP | Rp10.000 |")
        self.assertIn("<pre>", rendered)
        self.assertIn("┌", rendered)
        self.assertIn("VIP", rendered)
        self.assertIn("Rp10.000", rendered)

    def test_native_telegram_article_table_block_is_rendered(self):
        payload = {
            "blocks": [
                {"type": "heading", "size": 2, "text": "Welcome {NAME}"},
                {"type": "paragraph", "text": "Account information"},
                {"type": "table", "is_bordered": True, "cells": [
                    [{"text": "USER ID", "is_header": True}, {"text": "{ID}", "is_header": True}],
                    [{"text": "STATUS"}, {"text": "{VIP_COUNT} VIP"}],
                    [{"text": "SALDO"}, {"text": "Rp{CASHBACK_BALANCE}"}],
                ]},
            ]
        }
        rendered = rich_message_to_html(payload)
        self.assertIn("<b>Welcome {NAME}</b>", rendered)
        self.assertIn("<pre>", rendered)
        self.assertIn("USER ID", rendered)
        self.assertIn("{CASHBACK_BALANCE}", rendered)

    def test_native_article_custom_emoji_keeps_alternative_and_id(self):
        payload = {"blocks": [{"type": "paragraph", "text": [
            {"type": "bold", "text": "WELCOME "},
            {"type": "custom_emoji", "custom_emoji_id": "5368324170671202286",
             "alternative_text": "❗"},
        ]}]}
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI": "1"}):
            rendered = rich_message_to_html(payload)
        self.assertIn('<tg-emoji emoji-id="5368324170671202286">❗</tg-emoji>', rendered)

    def test_native_article_payload_is_read_from_ptb_api_kwargs(self):
        message = SimpleNamespace(api_kwargs={"rich_message": {"blocks": [
            {"type": "table", "cells": [[{"text": "A"}], [{"text": "B"}]]}
        ]}})
        self.assertEqual(get_rich_message_payload(message), message.api_kwargs["rich_message"])

    def test_plain_text_is_html_escaped(self):
        self.assertEqual(message_to_html("<not-a-tag>"), "&lt;not-a-tag&gt;")

    def test_formatted_article_can_contain_a_table(self):
        text = "Title\n| Item | Price |\n| --- | --- |\n| VIP | Rp10.000 |"
        entities = [{"type": "bold", "offset": 0, "length": 5}]
        rendered = message_to_html(text, entities)
        self.assertIn("<b>Title</b>", rendered)
        self.assertIn("<pre>", rendered)
        self.assertIn("Rp10.000", rendered)


    def test_premium_emoji_in_article_and_table_render_together(self):
        text = "👍\n| Item | Price |\n| --- | --- |\n| VIP | Rp10.000 |"
        entities = [{"type": "custom_emoji", "offset": 0, "length": 2,
                     "custom_emoji_id": "5368324170671202286"}]
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI": "1"}):
            rendered = message_to_html(text, entities)
        self.assertIn("<tg-emoji emoji-id=", rendered)
        self.assertIn("<pre>", rendered)
        self.assertIn("Rp10.000", rendered)

    def test_custom_emoji_inside_table_uses_unicode_fallback_and_keeps_table(self):
        text = "| Emoji |\n| --- |\n| 👍 |"
        entities = [{"type": "custom_emoji", "offset": 20, "length": 2,
                     "custom_emoji_id": "5368324170671202286"}]
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_MESSAGE_EMOJI": "1"}):
            rendered = message_to_html(text, entities)
        self.assertIn("<pre>", rendered)
        self.assertIn("👍", rendered)
        self.assertNotIn("<tg-emoji", rendered)


if __name__ == "__main__":
    unittest.main()
