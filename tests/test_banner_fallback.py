import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram.error import TelegramError

import sin_fileshare_db as db
import sin_banners


class BannerFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "banner-fallback.sqlite3")
        db.init_db()
        sin_banners.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    async def test_send_page_falls_back_to_text_when_photo_fails(self):
        bot = SimpleNamespace(
            send_photo=AsyncMock(side_effect=TelegramError("invalid file reference")),
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=10)),
        )
        with patch.object(sin_banners, "get_banner", return_value="stale-telegram-file-id"):
            result = await sin_banners.send_page(
                bot, 123, "district", "SIN DISTRICT", reply_markup=None
            )
        self.assertEqual(result.message_id, 10)
        bot.send_photo.assert_awaited_once()
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.kwargs["text"], "SIN DISTRICT")


    async def test_send_page_keeps_banner_when_page_text_exceeds_caption_limit(self):
        bot = SimpleNamespace(
            send_photo=AsyncMock(return_value=SimpleNamespace(message_id=12)),
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=13)),
        )
        long_text = "KATALOG\n" + ("Produk VIP\n" * 150)
        with patch.object(sin_banners, "get_banner", return_value="valid-banner-file-id"):
            result = await sin_banners.send_page(
                bot, 123, "listvip", long_text, reply_markup="keyboard"
            )
        self.assertEqual(result.message_id, 13)
        bot.send_photo.assert_awaited_once_with(
            chat_id=123, photo="valid-banner-file-id"
        )
        self.assertEqual(bot.send_message.await_args.kwargs["text"], long_text)
        self.assertEqual(bot.send_message.await_args.kwargs["reply_markup"], "keyboard")

    async def test_send_page_uses_text_when_no_banner_is_configured(self):
        bot = SimpleNamespace(
            send_photo=AsyncMock(),
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=11)),
        )
        with patch.object(sin_banners, "get_banner", return_value=None):
            await sin_banners.send_page(bot, 123, "district", "TEXT FALLBACK")
        bot.send_photo.assert_not_awaited()
        bot.send_message.assert_awaited_once()
