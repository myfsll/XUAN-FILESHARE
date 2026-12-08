from types import SimpleNamespace
import asyncio

import sin_media


def test_get_media_detects_all_supported_telegram_media():
    for attribute, kind in sin_media.MEDIA_TYPES:
        media = SimpleNamespace(file_id=f"id-{kind}")
        value = [SimpleNamespace(file_id=f"id-{kind}")] if kind == "photo" else media
        message = SimpleNamespace(**{attribute: value})
        found, found_kind = sin_media.get_media(message)
        assert found_kind == kind
        assert found.file_id == f"id-{kind}"


def test_get_media_ignores_text_only_message():
    found, kind = sin_media.get_media(SimpleNamespace(text="hello"))
    assert found is None
    assert kind is None


def test_send_media_uses_native_telegram_method_and_caption_rules():
    class FakeBot:
        async def send_video(self, **kwargs):
            return kwargs

        async def send_sticker(self, **kwargs):
            return kwargs

    video = asyncio.run(sin_media.send_media(
        FakeBot(), 123, "video-file-id", "video",
        caption="hello", protect_content=True,
    ))
    assert video == {
        "chat_id": 123, "video": "video-file-id",
        "protect_content": True, "caption": "hello",
    }

    sticker = asyncio.run(sin_media.send_media(
        FakeBot(), 123, "sticker-file-id", "sticker",
        caption="ignored",
    ))
    assert sticker == {
        "chat_id": 123, "sticker": "sticker-file-id",
        "protect_content": False,
    }
