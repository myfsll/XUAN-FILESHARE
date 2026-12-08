"""Telegram media type detection and delivery shared by single and batch links."""
from telegram.error import TelegramError

# Telegram Bot API media fields and their matching send methods.
MEDIA_TYPES = (
    ("photo", "photo"),
    ("video", "video"),
    ("animation", "animation"),
    ("audio", "audio"),
    ("voice", "voice"),
    ("video_note", "video_note"),
    ("sticker", "sticker"),
    ("document", "document"),
)

def get_media(message):
    """Return (Telegram media object, storage type) for supported media messages."""
    for attribute, kind in MEDIA_TYPES:
        value = getattr(message, attribute, None)
        if value:
            if kind == "photo":
                value = value[-1]
            return value, kind
    return None, None

async def send_media(bot, chat_id, file_id, file_type, caption=None, protect_content=False):
    """Send a stored Telegram file using its native media method."""
    method = {
        "photo": bot.send_photo,
        "video": bot.send_video,
        "animation": bot.send_animation,
        "audio": bot.send_audio,
        "voice": bot.send_voice,
        "video_note": bot.send_video_note,
        "sticker": bot.send_sticker,
        "document": bot.send_document,
    }.get(file_type, bot.send_document)
    kwargs = {"protect_content": protect_content}
    if file_type not in {"sticker", "video_note"} and caption:
        kwargs["caption"] = caption
    return await method(chat_id=chat_id, **({"photo" if file_type == "photo" else "video" if file_type == "video" else "animation" if file_type == "animation" else "audio" if file_type == "audio" else "voice" if file_type == "voice" else "video_note" if file_type == "video_note" else "sticker" if file_type == "sticker" else "document": file_id}), **kwargs)
