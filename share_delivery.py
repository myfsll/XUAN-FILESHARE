"""Bounded delivery tasks for the single polling process."""
import asyncio
import time
from contextlib import suppress

from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

import bot
import share_store as store
import sin_batch
import sin_fileshare_db as db

_active = set()


def items(sid):
    with db.connection() as c:
        return c.execute("SELECT position,state,attempts FROM delivery_events WHERE sid=? ORDER BY position",
                         (sid,)).fetchall()


async def send_one(api, sid, uid, code, revision, position):
    from force_subscribe import check_all_subscriptions
    for attempt in range(3):
        if attempt:
            channels = await asyncio.to_thread(db.list_required_channels)
            if channels and not all(ok for _, ok in await check_all_subscriptions(api, uid, channels)):
                raise store.Denied("Periksa keanggotaan sebelum melanjutkan.")
        claim = await asyncio.to_thread(store.claim, sid, uid, code, revision, bot.CHANNEL_ID, position)
        if not claim:
            return
        event, item = claim
        wait = 0
        mid = error = None
        stop = False
        try:
            if item is None:
                raise BadRequest("Missing file")
            protected = await asyncio.to_thread(db.get_setting, "protect_content")
            sent = await sin_batch.deliver_file(api, uid, item, protected == "ON")
            mid = sent.message_id
            state = "DELIVERED" if isinstance(mid, int) and mid > 0 else "UNKNOWN"
        except RetryAfter as exc:
            seconds = exc.retry_after
            wait = int(seconds.total_seconds() if hasattr(seconds, "total_seconds") else seconds) + 1
            wait = max(wait, 2 ** event["attempts"])
            state = "RETRY_PENDING" if event["attempts"] < 2 else "FAILED"
            error = "RetryAfter"
            stop = wait > 15 or state == "FAILED"
        except (BadRequest, Forbidden) as exc:
            state, error = "FAILED", type(exc).__name__
            stop = isinstance(exc, Forbidden)
        except Exception as exc:
            # Timeouts and network failures may occur after Telegram accepted the send.
            state, error, stop = "UNKNOWN", type(exc).__name__, True
        await asyncio.to_thread(store.finish, event, state, bot.DELETE_AFTER, mid, error, wait)
        if stop or state == "UNKNOWN":
            raise store.Denied("Pengiriman terhenti. Periksa status sebelum melanjutkan.")
        if state != "RETRY_PENDING":
            return
        await asyncio.sleep(wait)


async def run(api, uid, code, sid, revision):
    progress = None
    reason = ""
    try:
        events = await asyncio.to_thread(items, sid)
        total = len(events)
        if total > 1:
            with suppress(TelegramError):
                progress = await api.send_message(chat_id=uid, text=f"📦 Mengirim file · 0/{total}\nSesi {sid}")
        last = time.monotonic()
        for pos, state, attempts in events:
            if state in ("UNKNOWN", "DELIVERED") or attempts >= 3:
                continue
            if pos:
                await asyncio.sleep(1)
            await send_one(api, sid, uid, code, revision, pos)
            if progress and time.monotonic() - last >= 5 and pos+1 < total:
                last = time.monotonic()
                with suppress(TelegramError):
                    await progress.edit_text(f"📦 Mengirim file · {pos+1}/{total}\nSesi {sid}")
    except store.Denied as exc:
        reason = str(exc)
    finally:
        try:
            await asyncio.to_thread(store.release, sid)
        finally:
            _active.discard(uid)
    final = await asyncio.to_thread(items, sid)
    states = [r["state"] for r in final]
    text = (f"Berhasil {states.count('DELIVERED')}/{len(states)} · Gagal {states.count('FAILED')}"
            f" · Belum pasti {states.count('UNKNOWN')}")
    if "DELIVERED" in states:
        text += f"\nFile kiriman dijadwalkan dihapus setelah {bot.DELETE_AFTER} detik."
    if reason:
        text += "\n" + reason
    if "UNKNOWN" in states:
        text += f"\nHubungi admin untuk meninjau sesi {sid}."
    if any(r["attempts"] < 3 and r["state"] in ("PENDING", "FAILED", "RETRY_PENDING") for r in final):
        text += f"\nLanjutkan file yang aman dengan /resume {sid}"
    with suppress(TelegramError):
        if progress:
            await progress.edit_text(text)
        else:
            await api.send_message(chat_id=uid, text=text)


async def launch(context, uid, code, request, revision, sid):
    if uid in _active or len(_active) >= 4:
        raise store.Denied("Pengiriman sedang sibuk. Coba sebentar lagi.")
    _active.add(uid)
    try:
        sid = await asyncio.to_thread(store.reserve, code, uid, request, revision, bot.CHANNEL_ID, sid)
    except BaseException:
        _active.discard(uid)
        raise
    job = run(context.bot, uid, code, sid, revision)
    app = getattr(context, "application", None)
    if getattr(app, "running", False) is True:
        app.create_task(job)
    else:
        await job
