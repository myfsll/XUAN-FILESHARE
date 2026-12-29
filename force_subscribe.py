"""Per-user Force Subscribe verification and dynamic Telegram keyboard helpers."""
import logging

from telegram import InlineKeyboardMarkup
from premium_emoji import PremiumInlineKeyboardButton as InlineKeyboardButton
from telegram.error import TelegramError

logger = logging.getLogger(__name__)

MEMBER_STATUSES = {"member", "administrator", "creator"}


async def is_user_subscribed(bot, user_id, channel):
    """Return True only when Telegram positively confirms membership."""
    member = await bot.get_chat_member(chat_id=channel["chat_id"], user_id=user_id)
    status = getattr(member, "status", None)
    if status in MEMBER_STATUSES:
        return True
    return status == "restricted" and bool(getattr(member, "is_member", False))


async def check_all_subscriptions(bot, user_id, channels):
    """Check every channel independently; API failures fail closed for that channel."""
    results = []
    for original in channels:
        channel = dict(original)
        try:
            joined = await is_user_subscribed(bot, user_id, channel)
            channel["_check_error"] = False
        except TelegramError:
            logger.exception(
                "Force Subscribe membership check failed for user=%s channel=%s",
                user_id, channel.get("chat_id"),
            )
            joined = False
            channel["_check_error"] = True
        results.append((channel, joined))
    return results


def subscription_keyboard(results):
    """Build a per-user keyboard with two channel buttons per row."""
    from keyboard_layout import build_two_column_keyboard, build_single_column_keyboard
    buttons = []
    for item in results:
        if isinstance(item, tuple):
            channel, joined = item
        else:
            channel = item
            joined = bool(channel.get("_joined", False))
        buttons.append(InlineKeyboardButton(
            text=f"JOIN {channel['title'][:15]}",
            url=channel["join_url"],
            style="success" if joined else "primary",
        ))
    rows = list(build_two_column_keyboard(buttons).inline_keyboard)
    rows.extend(build_single_column_keyboard([
        InlineKeyboardButton(
            text="CHECK SUBSCRIPTION",
            callback_data="sin_check_subscription",
            style="success",
        )
    ]).inline_keyboard)
    return InlineKeyboardMarkup(rows)

def subscription_message(results):
    missing = [channel for channel, joined in results if not joined]
    unavailable = [channel for channel in missing if channel.get("_check_error")]
    lines = []
    if missing:
        lines.append("Silakan bergabung ke semua channel yang masih belum terpenuhi:")
        lines.extend(f"• {c['title']}" for c in missing)
    if unavailable:
        lines.extend([
            "",
            "⚠️ Status beberapa channel belum dapat diverifikasi oleh Telegram. "
            "Akses tetap dikunci sampai pemeriksaan berhasil.",
        ])
    lines.extend(["", "Setelah bergabung, tekan CHECK SUBSCRIPTION."])
    return "🔒 <b>AKSES DIBATASI</b>\n\n" + "\n".join(lines)
