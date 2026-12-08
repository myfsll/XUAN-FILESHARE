"""Telegram media type detection and delivery shared by single and batch links."""

# Supported Telegram message media, mapped to the matching Bot API send method
# and required media argument. Documents cover arbitrary file extensions.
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

SEND_METHODS = {
    "photo": ("send_photo", "photo"),
    "video": ("send_video", "video"),
    "animation": ("send_animation", "animation"),
    "audio": ("send_audio", "audio"),
    "voice": ("send_voice", "voice"),
    "video_note": ("send_video_note", "video_note"),
    "sticker": ("send_sticker", "sticker"),
    "document": ("send_document", "document"),
}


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
    method_name, argument_name = SEND_METHODS.get(file_type, SEND_METHODS["document"])
    method = getattr(bot, method_name)
    kwargs = {"protect_content": protect_content, argument_name: file_id}
    if file_type not in {"sticker", "video_note"} and caption:
        kwargs["caption"] = caption
    return await method(chat_id=chat_id, **kwargs)
