import importlib
import os
import unittest
from unittest.mock import patch

import premium_emoji


class PremiumEmojiMappingTests(unittest.TestCase):
    def test_mapping_contains_verified_pack_ids(self):
        self.assertEqual(premium_emoji.PREMIUM_EMOJI["home"], "5257963315258204021")
        self.assertEqual(premium_emoji.PREMIUM_EMOJI["settings"], "5258096772776991776")
        self.assertEqual(premium_emoji.PREMIUM_EMOJI["wallet"], "5258204546391351475")
        self.assertEqual(premium_emoji.PREMIUM_EMOJI["delete"], "5258130763148172425")

    def test_disabled_by_default_does_not_attach_custom_id(self):
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS": "0"}):
            module = importlib.reload(premium_emoji)
            button = module.PremiumInlineKeyboardButton(
                "PENGATURAN", callback_data="settings:open"
            )
            self.assertIsNone(button.icon_custom_emoji_id)
            self.assertEqual(button.text, "PENGATURAN")
            self.assertEqual(button.callback_data, "settings:open")
        importlib.reload(premium_emoji)

    def test_enabled_maps_button_without_changing_callback(self):
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS": "1"}):
            module = importlib.reload(premium_emoji)
            button = module.PremiumInlineKeyboardButton(
                "PENGATURAN", callback_data="settings:open"
            )
            self.assertEqual(button.icon_custom_emoji_id, "5258096772776991776")
            self.assertEqual(button.text, "PENGATURAN")
            self.assertEqual(button.callback_data, "settings:open")
        importlib.reload(premium_emoji)

    def test_mapping_avoids_profile_file_substring_collision(self):
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS": "1"}):
            module = importlib.reload(premium_emoji)
            self.assertEqual(
                module.icon_for_button("PROFIL", "profile:open"),
                module.PREMIUM_EMOJI["profile"],
            )
        importlib.reload(premium_emoji)

    def test_unknown_button_keeps_no_custom_icon(self):
        with patch.dict(os.environ, {"SIN_HUB_ENABLE_PREMIUM_BUTTON_ICONS": "1"}):
            module = importlib.reload(premium_emoji)
            button = module.PremiumInlineKeyboardButton(
                "LABEL ASLI", callback_data="unmapped:keep"
            )
            self.assertIsNone(button.icon_custom_emoji_id)
            self.assertEqual(button.text, "LABEL ASLI")
            self.assertEqual(button.callback_data, "unmapped:keep")
        importlib.reload(premium_emoji)


if __name__ == "__main__":
    unittest.main()
