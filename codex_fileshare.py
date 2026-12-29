"""CodeXBotz-compatible File Sharing link codec and delivery helpers.

This is a python-telegram-bot adapter of the public CodeXBotz/File-Sharing-Bot
link format. It deliberately reuses SIN HUB's existing Bot API client, SQLite
storage, force-subscribe gate, and channel configuration; no second Pyrogram
client or MongoDB is started.
"""
import base64
import re


def encode_payload(value: str) -> str:
    raw = base64.urlsafe_b64encode(value.encode("ascii")).decode("ascii")
    return raw.rstrip("=")


def decode_payload(token: str) -> str:
    token = str(token or "").strip().rstrip("=")
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
        raise ValueError("Invalid File Share token")
    padded = token + "=" * (-len(token) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("Invalid File Share token") from exc


def build_message_link(message_id: int, channel_id: int) -> str:
    if int(message_id) <= 0 or int(channel_id) == 0:
        raise ValueError("Invalid storage message or channel ID")
    return encode_payload(f"get-{int(message_id) * abs(int(channel_id))}")


def build_range_link(first_message_id: int, last_message_id: int, channel_id: int) -> str:
    first, last, multiplier = int(first_message_id), int(last_message_id), abs(int(channel_id))
    if first <= 0 or last <= 0 or multiplier <= 0:
        raise ValueError("Invalid File Share message range")
    return encode_payload(f"get-{first * multiplier}-{last * multiplier}")


def parse_message_link(token: str, channel_id: int):
    """Return ordered Telegram storage message IDs or None for a non-CodeX token."""
    try:
        payload = decode_payload(token)
    except ValueError:
        return None
    parts = payload.split("-")
    if len(parts) not in (2, 3) or parts[0] != "get":
        return None
    multiplier = abs(int(channel_id))
    if multiplier <= 0:
        raise ValueError("CHANNEL_ID must be configured for CodeX File Share links")
    try:
        encoded_ids = [int(part) for part in parts[1:]]
    except ValueError:
        return None
    if any(value <= 0 or value % multiplier for value in encoded_ids):
        return None
    ids = [value // multiplier for value in encoded_ids]
    if len(ids) == 1:
        return ids
    first, last = ids
    step = 1 if first <= last else -1
    if abs(last - first) > 500:
        raise ValueError("File Share batch exceeds the 500-message safety limit")
    return list(range(first, last + step, step))
