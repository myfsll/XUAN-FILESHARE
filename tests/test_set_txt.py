import os
import tempfile
import unittest

import sin_fileshare_db as db
import set_txt


class SetTxtTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp.name, "set-txt.sqlite3")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.old_path
        self.temp.cleanup()

    def test_multiple_messages_are_combined_into_one_table_article(self):
        pending = {}
        first = "| Field | Value |\n| --- | --- |\n| USER ID | {ID} |"
        second = "WELCOME {NAME}\nSTATUS {VIP_COUNT} VIP"
        set_txt.append_rich_message(pending, first)
        rendered = set_txt.append_rich_message(pending, second)
        self.assertIn("┌", rendered)
        self.assertIn("USER ID", rendered)
        self.assertIn("WELCOME {NAME}", rendered)
        self.assertIn("STATUS {VIP_COUNT} VIP", rendered)
        self.assertEqual(pending["draft_source"], first + "\n" + second)

    def test_multiple_message_entity_offsets_use_utf16_units(self):
        pending = {}
        set_txt.append_rich_message(pending, "😀")
        entity = {"type": "bold", "offset": 0, "length": 4}
        set_txt.append_rich_message(pending, "Bold", [entity])
        self.assertEqual(pending["draft_source_entities"][0]["offset"], 3)
        self.assertEqual(pending["draft_source_entities"][0]["length"], 4)
        self.assertIn("<b>Bold</b>", pending["draft"])

    def test_text_persists_and_reset_restores_default(self):
        value = "<b>Halo</b> ✨\nBaris kedua"
        set_txt.validate_text(value)
        set_txt.set_text("welcome", value)
        self.assertEqual(set_txt.get_text("welcome"), value)
        # A new DB connection reads the persisted value, not process-only state.
        self.assertEqual(db.get_setting("txt_welcome"), value)
        set_txt.reset_text("welcome")
        self.assertEqual(set_txt.get_text("welcome"), set_txt.DEFAULTS["welcome"])

    def test_reset_all_restores_every_default(self):
        for key in set_txt.DEFAULTS:
            set_txt.set_text(key, "custom")
        set_txt.reset_all()
        for key, value in set_txt.DEFAULTS.items():
            self.assertEqual(set_txt.get_text(key), value)

    def test_multiline_emoji_html_validation(self):
        value = "<b>Halo ✨</b>\n<i>Baris kedua</i>"
        self.assertEqual(set_txt.validate_text(value), value)

    def test_rich_text_and_custom_emoji_metadata_persist(self):
        value = '<b>Halo</b> <tg-emoji emoji-id="5368324170671202286">👍</tg-emoji>'
        entities = [{"type": "custom_emoji", "offset": 5, "length": 2,
                     "custom_emoji_id": "5368324170671202286"}]
        set_txt.set_rich_text("welcome", value, entities)
        self.assertEqual(set_txt.get_text("welcome"), value)
        self.assertEqual(set_txt.get_entities("welcome"), entities)

    def test_legacy_set_text_clears_stale_entity_metadata(self):
        set_txt.set_rich_text("welcome", "<b>Rich</b>", [
            {"type": "custom_emoji", "offset": 0, "length": 2, "custom_emoji_id": "123456"}
        ])
        set_txt.set_text("welcome", "Legacy HTML")
        self.assertEqual(set_txt.get_entities("welcome"), [])

    def test_custom_emoji_html_requires_valid_telegram_id(self):
        valid = '<tg-emoji emoji-id="5368324170671202286">👍</tg-emoji>'
        self.assertEqual(set_txt.validate_text(valid), valid)
        with self.assertRaises(ValueError):
            set_txt.validate_text('<tg-emoji emoji-id="bad">👍</tg-emoji>')

    def test_empty_and_malformed_html_rejected(self):
        with self.assertRaises(ValueError):
            set_txt.validate_text("   ")
        with self.assertRaises(ValueError):
            set_txt.validate_text("<b>belum ditutup")

    def test_user_placeholders_are_escaped_and_mention_is_clickable(self):
        original = set_txt.get_text("welcome")
        try:
            set_txt.set_text("welcome", "{NAME}|{USERNAME}|{MENTION}|{ID}")
            rendered = set_txt.render_text("welcome", {
                "id": 12345, "first_name": "<Ayu>", "last_name": "Test", "username": None
            })
            self.assertIn("&lt;Ayu&gt; Test", rendered)
            self.assertIn("Tidak tersedia", rendered)
            self.assertIn('href="tg://user?id=12345"', rendered)
            self.assertNotIn("{NAME}", rendered)
        finally:
            set_txt.set_text("welcome", original)

    def test_dynamic_welcome_vip_and_cashback_placeholders(self):
        original = set_txt.get_text("welcome")
        try:
            set_txt.set_text("welcome", "Halo {NAME} / {ID}\nSTATUS {VIP_COUNT} VIP\nSALDO Rp{CASHBACK_BALANCE}")
            rendered = set_txt.render_text(
                "welcome",
                {"id": 55, "first_name": "<Ayu>", "last_name": "Test"},
                context={"vip_count": 2, "cashback_balance": "5.000"},
            )
            self.assertEqual(
                rendered,
                "Halo &lt;Ayu&gt; Test / 55\nSTATUS 2 VIP\nSALDO Rp5.000",
            )
        finally:
            set_txt.set_text("welcome", original)

    def test_broadcast_message_placeholder_is_personalized_and_escaped(self):
        original = set_txt.get_text("broadcast")
        try:
            set_txt.set_text("broadcast", "<b>{NAME}</b>: {MESSAGE}")
            rendered = set_txt.render_text(
                "broadcast",
                {"user_id": 55, "first_name": "<Admin>", "username": None},
                context={"message": "<hello>"},
            )
            self.assertEqual(rendered, "<b>&lt;Admin&gt;</b>: &lt;hello&gt;")
        finally:
            set_txt.set_text("broadcast", original)

    def test_contextless_transaction_placeholders_have_fallback(self):
        original = set_txt.get_text("order")
        try:
            set_txt.set_text("order", "{ORDER_ID}|{PRODUCT_NAME}|{PRICE}|{STATUS}")
            rendered = set_txt.render_text("order", {"id": 7, "first_name": "A"})
            self.assertEqual(rendered, "Tidak tersedia|Tidak tersedia|Tidak tersedia|Tidak tersedia")
        finally:
            set_txt.set_text("order", original)



    def test_native_rich_message_is_stored_without_flattening_table(self):
        payload = {"blocks": [{"type": "table", "is_bordered": True, "cells": [
            [{"text": "USER ID", "is_header": True}, {"text": "{ID}"}],
            [{"text": "SALDO"}, {"text": "Rp{CASHBACK_BALANCE}"}],
        ]}]}
        set_txt.set_native_rich_message("welcome", payload)
        stored = set_txt.get_native_rich_message("welcome")
        self.assertEqual(stored, payload)
        self.assertEqual(stored["blocks"][0]["type"], "table")
        self.assertTrue(stored["blocks"][0]["is_bordered"])

    def test_legacy_text_update_clears_native_rich_message(self):
        set_txt.set_native_rich_message("welcome", {"blocks": [{"type": "table", "cells": []}]})
        set_txt.set_text("welcome", "Legacy text")
        self.assertIsNone(set_txt.get_native_rich_message("welcome"))

    def test_reset_clears_native_rich_message(self):
        set_txt.set_native_rich_message("welcome", {"blocks": [{"type": "table", "cells": []}]})
        set_txt.reset_text("welcome")
        self.assertIsNone(set_txt.get_native_rich_message("welcome"))

    def test_set_txt_registers_message_handler_for_article_updates(self):
        class RecordingApplication:
            def __init__(self):
                self.handlers = []

            def add_handler(self, handler, group=0):
                self.handlers.append((handler, group))

        application = RecordingApplication()
        set_txt.register(application)
        message_handlers = [
            (handler, group)
            for handler, group in application.handlers
            if isinstance(handler, set_txt.MessageHandler)
        ]
        self.assertTrue(message_handlers)
        self.assertTrue(any(group >= 0 for _, group in message_handlers))


if __name__ == "__main__":
    unittest.main()
