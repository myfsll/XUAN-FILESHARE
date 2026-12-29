import os
import tempfile
import unittest
from types import SimpleNamespace

import codex_fileshare
import sin_fileshare_db as db
import sin_welcome


class CodeXBotzLinkCompatibilityTests(unittest.TestCase):
    def test_single_message_round_trip_matches_upstream_format(self):
        token = codex_fileshare.build_message_link(123, -1001234567890)
        self.assertEqual(
            codex_fileshare.decode_payload(token),
            f"get-{123 * 1001234567890}",
        )
        self.assertEqual(codex_fileshare.parse_message_link(token, -1001234567890), [123])

    def test_range_round_trip_supports_ascending_and_descending(self):
        ascending = codex_fileshare.build_range_link(10, 12, -1001234567890)
        descending = codex_fileshare.build_range_link(12, 10, -1001234567890)
        self.assertEqual(
            codex_fileshare.parse_message_link(ascending, -1001234567890),
            [10, 11, 12],
        )
        self.assertEqual(
            codex_fileshare.parse_message_link(descending, -1001234567890),
            [12, 11, 10],
        )

    def test_non_codex_payload_is_not_misclassified(self):
        self.assertIsNone(codex_fileshare.parse_message_link("legacy-file-code", -1001234567890))

    def test_invalid_channel_and_oversized_batch_are_rejected(self):
        with self.assertRaises(ValueError):
            codex_fileshare.build_message_link(10, 0)
        token = codex_fileshare.build_range_link(1, 502, -1001234567890)
        with self.assertRaises(ValueError):
            codex_fileshare.parse_message_link(token, -1001234567890)


if __name__ == "__main__":
    unittest.main()
