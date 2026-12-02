"""Fail-closed Force Subscribe checks and Telegram UI helpers."""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError

MEMBER_STATUSES = {"member", "administrator", "creator"}


async def is_user_subscribed(bot, user_id, channel):
    """Return True only for a positively confirmed membership."""
    member = await bot.get_chat_member(chat_id=channel["chat_id"], user_id=user_id)
    status = getattr(member, "status", None)
    if status in MEMBER_STATUSES:
        return True
    return status == "restricted" and bool(getattr(member, "is_member", False))


async def check_all_subscriptions(bot, user_id, channels):
    """Fail closed: API errors are surfaced separately, never treated as joined."""
    results = []
    for channel in channels:
        joined = await is_user_subscribed(bot, user_id, channel)
        results.append((channel, joined))
    return results


def subscription_keyboard(channels):
    rows = []
    for channel in channels:
        rows.append([InlineKeyboardButton(
            text=f"JOIN {channel['title'][:45]}",
            url=channel["join_url"],
        )])
    rows.append([InlineKeyboardButton(
        text="CHECK SUBSCRIPTION",
        callback_data="sin_check_subscription",
    )])
    return InlineKeyboardMarkup(rows)


def subscription_message(channels):
    names = "\n".join(f"• {c['title']}" for c in channels)
    return (
        "🔒 <b>AKSES DIBATASI</b>\n\n"
        "Silakan bergabung ke semua channel wajib berikut, lalu tekan "
        "<b>CHECK SUBSCRIPTION</b>.\n\n"
        f"{names}"
    )
