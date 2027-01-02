import json
import unittest
from types import SimpleNamespace

from rich_text_engine import entities_to_html, entities_json, message_to_html, serialize_entities


class RichTextEngineTests(unittest.TestCase):
    def test_utf16_offsets_preserve_custom_emoji_after_astral_character(self):
        entity = SimpleNamespace(
            type="custom_emoji", offset=2, length=2,
            custom_emoji_id="5368324170671202286", url=None, language=None, user=None,
        )
        rendered = entities_to_html("😀👍!", [entity])
        self.assertEqual(
            rendered,
            "😀<tg-emoji emoji-id=\"5368324170671202286\">👍</tg-emoji>!",
        )

    def test_formatting_and_link_entities_are_preserved(self):
        entities = [
            {"type": "bold", "offset": 0, "length": 4},
            {"type": "text_link", "offset": 5, "length": 4, "url": "https://example.com"},
        ]
        rendered = entities_to_html("Bold link", entities)
        self.assertIn("<b>Bold</b>", rendered)
        self.assertIn('<a href="https://example.com">link</a>', rendered)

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

    def test_plain_text_is_html_escaped(self):
        self.assertEqual(message_to_html("<not-a-tag>"), "&lt;not-a-tag&gt;")

    def test_formatted_article_can_contain_a_table(self):
        text = "Title\\n| Item | Price |\\n| --- | --- |\\n| VIP | Rp10.000 |"
        entities = [{"type": "bold", "offset": 0, "length": 5}]
        rendered = message_to_html(text, entities)
        self.assertIn("<b>Title</b>", rendered)
        self.assertIn("<pre>", rendered)
        self.assertIn("Rp10.000", rendered)


if __name__ == "__main__":
    unittest.main()
