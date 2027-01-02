"""Shared display helpers for the private SIN-HUB interface."""
import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from cashback import _money as rupiah

WIB = ZoneInfo("Asia/Jakarta")
EXPIRED = "⌛ Sesi telah berakhir. Silakan buka menu utama."
DENIED = "🔒 Kamu tidak memiliki akses ke menu ini."
ERROR = "❌ Terjadi kendala. Silakan coba kembali."


def greeting(now=None):
    hour = (now or datetime.now(WIB)).astimezone(WIB).hour
    part = ("pagi" if 5 <= hour < 11 else "siang" if 11 <= hour < 15
            else "sore" if 15 <= hour < 18 else "malam")
    return f"Selamat {part}"


def timestamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(WIB).strftime("%d/%m/%Y · %H.%M WIB")
    except (ValueError, OverflowError):
        return "Belum tersedia"


def username(user):
    name = getattr(user, "username", None)
    return "@" + html.escape(name.lstrip("@")) if name else "-"


def full_name(user):
    return " ".join(filter(None, (getattr(user, "first_name", None),
                                  getattr(user, "last_name", None)))) or "Pengguna"


def page_bounds(index, count, size=5):
    pages = max(1, (count + size - 1) // size)
    return max(0, min(index, pages - 1)), pages


def indicator(status):
    return {"completed": "🟢", "awaiting_payment": "🟡", "cancellation_requested": "🟡",
            "payment_failed": "🔴", "delivery_failed": "🔴", "expired": "⚫",
            "cancelled": "⚪"}.get(status, "🔵")
