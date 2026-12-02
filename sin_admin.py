"""Admin command handlers for SIN - FILE SHARE."""
import asyncio
import os
import shutil
import sqlite3
import time
from datetime import datetime, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError, RetryAfter
from telegram.ext import CommandHandler, CallbackQueryHandler

import sin_fileshare_db as db

STARTED_AT = time.monotonic()


def _admin(update):
    import bot
    return bool(update.effective_user and update.effective_user.id in bot.ADMIN_IDS)


async def _deny(update):
    if not _admin(update):
        if update.effective_message:
            await update.effective_message.reply_text("⛔ Khusus admin.")
        return True
    return False


def _human_bytes(value):
    value = float(value or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024


async def users(update, context):
    if await _deny(update): return
    page = max(1, int(context.args[0])) if context.args and context.args[0].isdigit() else 1
    rows = db.list_users(15, (page - 1) * 15)
    if not rows:
        await update.effective_message.reply_text("Belum ada pengguna pada halaman ini."); return
    lines = [f"{r['user_id']} | @{r['username'] or '-'} | {r['first_name'] or '-'} | {'BAN' if r['is_banned'] else 'OK'}" for r in rows]
    await update.effective_message.reply_text("USERS — halaman %s\n%s\n\nGunakan /users <halaman>." % (page, "\n".join(lines)))


async def userinfo(update, context):
    if await _deny(update): return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /userinfo <USER_ID>"); return
    r = db.get_user(context.args[0])
    if not r:
        await update.effective_message.reply_text("Pengguna tidak ditemukan."); return
    await update.effective_message.reply_text(
        f"USER INFO\nID: {r['user_id']}\nUsername: @{r['username'] or '-'}\nNama: {r['first_name'] or '-'}\nPertama: {r['first_seen']}\nTerakhir: {r['last_seen']}\nStatus: {'BANNED' if r['is_banned'] else 'ACTIVE'}"
    )


async def ban(update, context):
    if await _deny(update): return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /ban <USER_ID>"); return
    import bot
    uid = int(context.args[0])
    if uid in bot.ADMIN_IDS:
        await update.effective_message.reply_text("Admin tidak boleh diblokir."); return
    if not db.set_user_banned(uid, True):
        await update.effective_message.reply_text("User tidak ditemukan."); return
    await update.effective_message.reply_text(f"Pengguna {uid} diblokir.")


async def unban(update, context):
    if await _deny(update): return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Format: /unban <USER_ID>"); return
    if not db.set_user_banned(context.args[0], False):
        await update.effective_message.reply_text("User tidak ditemukan."); return
    await update.effective_message.reply_text("Blokir pengguna dibuka.")


async def banned(update, context):
    if await _deny(update): return
    page = max(1, int(context.args[0])) if context.args and context.args[0].isdigit() else 1
    rows = db.list_users(15, (page - 1) * 15, True)
    await update.effective_message.reply_text("DAFTAR BANNED — halaman %s\n%s" % (page, "\n".join(str(r["user_id"]) for r in rows) or "Kosong."))

async def userstats(update, context):
    if await _deny(update): return
    s = db.user_counts()
    await update.effective_message.reply_text(f"Total: {s['total'] or 0}\nAktif 30 hari: {s['active'] or 0}\nBanned: {s['banned'] or 0}")


async def files(update, context):
    if await _deny(update): return
    page = max(1, int(context.args[0])) if context.args and context.args[0].isdigit() else 1
    rows = db.search_files("") if False else []
    from sin_fileshare_db import connection
    with connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT code,file_type,file_name,file_size,created_at FROM shared_files ORDER BY created_at DESC LIMIT 15 OFFSET ?", ((page-1)*15,)).fetchall()]
    await update.effective_message.reply_text("FILES — halaman %s\n%s" % (page, "\n".join(f"{r['code']} | {r['file_name'] or r['file_type']} | {_human_bytes(r['file_size'])}" for r in rows) or "Kosong."))


async def fileinfo(update, context):
    if await _deny(update): return
    if not context.args:
        await update.effective_message.reply_text("Format: /fileinfo <FILE_ID>"); return
    f = db.get_file(context.args[0])
    if not f:
        await update.effective_message.reply_text("File tidak ditemukan."); return
    await update.effective_message.reply_text(f"File: {context.args[0]}\nJenis: {f['file_type']}\nNama: {f.get('file_name') or '-'}\nUkuran: {_human_bytes(f.get('file_size'))}\nPemilik: {f.get('owner_id') or '-'}\nDibuat: {f['created_at']}")


async def searchfile(update, context):
    if await _deny(update): return
    q = " ".join(context.args).strip()
    if not q:
        await update.effective_message.reply_text("Format: /searchfile <QUERY>"); return
    rows = db.search_files(q)
    await update.effective_message.reply_text("\n".join(f"{r['code']} | {r.get('file_name') or r['file_type']}" for r in rows) or "Tidak ada hasil.")


async def deletefile(update, context):
    if await _deny(update): return
    if not context.args:
        await update.effective_message.reply_text("Format: /deletefile <FILE_ID>"); return
    code = context.args[0]
    f = db.get_file(code)
    if not f:
        await update.effective_message.reply_text("File tidak ditemukan."); return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("KONFIRMASI HAPUS", callback_data=f"adm_del_file:{code}"), InlineKeyboardButton("BATAL", callback_data="adm_cancel")]])
    await update.effective_message.reply_text("Hapus file dari indeks? File yang direferensikan batch tidak dapat dihapus.", reply_markup=kb)


async def admin_confirm(update, context):
    q = update.callback_query
    if not _admin(update):
        await q.answer("Khusus admin", show_alert=True); return
    await q.answer()
    data = q.data
    if data == "adm_cancel":
        await q.edit_message_text("Operasi dibatalkan."); return
    if data.startswith("adm_del_file:"):
        code = data.split(":",1)[1]
        stored = db.get_file(code)
        if db.file_is_batch_referenced(code):
            await q.edit_message_text("File tidak dapat dihapus kerana masih digunakan oleh satu atau lebih batch.")
            return
        if stored and stored.get("storage_message_id") and stored.get("storage_chat_id"):
            try:
                await context.bot.delete_message(chat_id=stored["storage_chat_id"], message_id=stored["storage_message_id"])
            except TelegramError:
                await q.edit_message_text("Pesan storage gagal dihapus; indeks dipertahankan agar link tidak rusak.")
                return
        ok = db.delete_file_if_unreferenced(code)
        await q.edit_message_text("File dan indeks berhasil dihapus." if ok else "Tidak dihapus: file tidak ada atau masih direferensikan batch.")
    elif data.startswith("adm_del_batch:"):
        batch_id = data.split(":",1)[1]
        ok = db.deactivate_batch(batch_id)
        await q.edit_message_text("Batch dinonaktifkan." if ok else "Batch tidak ditemukan/ sudah nonaktif.")


async def storage_info(update, context):
    if await _deny(update): return
    s = db.dashboard_stats()
    await update.effective_message.reply_text(f"File terindeks: {s['files']}\nUkuran metadata: {_human_bytes(s['storage_bytes'])}\nCatatan: ukuran hanya akurat untuk file yang mengirim metadata ukuran.")


async def cleanup(update, context):
    if await _deny(update): return
    now = time.monotonic()
    expired_sessions = 0
    removed_indexes = 0
    for user_data in context.application.user_data.values():
        session = user_data.get("sin_batch_upload")
        if session and now - session.get("created", now) > 7200:
            for code in session.get("codes", []):
                stored = db.get_file(code)
                if stored and stored.get("storage_message_id") and stored.get("storage_chat_id"):
                    try:
                        await context.bot.delete_message(chat_id=stored["storage_chat_id"], message_id=stored["storage_message_id"])
                    except TelegramError:
                        continue
                if db.delete_file_if_unreferenced(code):
                    removed_indexes += 1
            user_data.pop("sin_batch_upload", None)
            expired_sessions += 1
    await update.effective_message.reply_text(
        f"Cleanup selesai. Session kedaluwarsa: {expired_sessions}; indeks file orphan dihapus: {removed_indexes}. "
        "Pesan sumber di channel storage tidak dihapus kerana message_id storage belum disimpan."
    )


async def batches(update, context):
    if await _deny(update): return
    page = max(1, int(context.args[0])) if context.args and context.args[0].isdigit() else 1
    rows = db.list_batches(15, (page-1)*15)
    await update.effective_message.reply_text("BATCHES — halaman %s\n%s" % (page, "\n".join(f"{r['batch_id']} | {r['file_count']} file | {r['status']} | {r['access_count']} akses" for r in rows) or "Kosong."))


async def batchinfo(update, context):
    if await _deny(update): return
    if not context.args:
        await update.effective_message.reply_text("Format: /batchinfo <BATCH_ID>"); return
    b = db.get_batch(context.args[0])
    if not b:
        await update.effective_message.reply_text("Batch tidak ditemukan."); return
    size = sum(int(f.get("file_size") or 0) for f in b["files"])
    await update.effective_message.reply_text(f"Batch: {b['batch_id']}\nToken: {b['token']}\nStatus: {b['status']}\nOwner: {b['owner_id']}\nFile: {len(b['files'])}\nUkuran: {_human_bytes(size)}\nAkses: {b['access_count']}\nDibuat: {b['created_at']}")


async def deletebatch(update, context):
    if await _deny(update): return
    if not context.args:
        await update.effective_message.reply_text("Format: /deletebatch <BATCH_ID>"); return
    bid = context.args[0]
    if not db.get_batch(bid):
        await update.effective_message.reply_text("Batch tidak ditemukan."); return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("NONAKTIFKAN BATCH", callback_data=f"adm_del_batch:{bid}"), InlineKeyboardButton("BATAL", callback_data="adm_cancel")]])
    await update.effective_message.reply_text("Nonaktifkan batch? File sumber tidak akan dihapus.", reply_markup=kb)


async def searchbatch(update, context):
    if await _deny(update): return
    q = " ".join(context.args).strip()
    if not q:
        await update.effective_message.reply_text("Format: /searchbatch <QUERY>"); return
    rows = db.list_batches(20, 0, q)
    await update.effective_message.reply_text("\n".join(f"{r['batch_id']} | {r['name'] or '-'} | {r['file_count']} file" for r in rows) or "Tidak ada hasil.")


async def batch_stats(update, context):
    if await _deny(update): return
    s = db.dashboard_stats()
    await update.effective_message.reply_text(f"Batch aktif: {s['batches']}\nTotal file: {s['files']}\nTotal link: {s['links']}")


async def setbatchlimit(update, context):
    if await _deny(update): return
    if not context.args or not context.args[0].isdigit() or not 1 <= int(context.args[0]) <= 100:
        await update.effective_message.reply_text("Format: /setbatchlimit <NUMBER> (1-100)"); return
    db.set_setting("batch_limit", int(context.args[0]))
    await update.effective_message.reply_text(f"Batas file per batch diatur menjadi {context.args[0]}.")


async def stats(update, context):
    if await _deny(update): return
    s = db.dashboard_stats()
    await update.effective_message.reply_text(f"STATISTICS\nPengguna: {s['users']}\nAktif 30 hari: {s['active_users']}\nFile: {s['files']}\nBatch aktif: {s['batches']}\nLink: {s['links']}\nPengiriman sukses: {s['deliveries']}\nUkuran tercatat: {_human_bytes(s['storage_bytes'])}\nForce Subscribe: {len(db.list_required_channels())} channel\nDatabase: {db.database_stats()['integrity']}")


async def uptime(update, context):
    if await _deny(update): return
    sec = int(time.monotonic() - STARTED_AT)
    await update.effective_message.reply_text(f"Uptime: {sec//86400} hari {(sec%86400)//3600} jam {(sec%3600)//60} menit")


async def ping(update, context):
    if await _deny(update): return
    t = time.monotonic()
    m = await update.effective_message.reply_text("Pong.")
    await m.edit_text(f"Pong: {(time.monotonic()-t)*1000:.1f} ms")


async def system_info(update, context):
    if await _deny(update): return
    try:
        import psutil
        text = f"CPU: {psutil.cpu_percent(interval=None)}%\nRAM: {psutil.virtual_memory().percent}%"
    except ImportError:
        text = f"CPU/RAM: psutil belum terpasang. Python {os.sys.version.split()[0]}"
    await update.effective_message.reply_text(text)


async def activity(update, context):
    if await _deny(update): return
    s = db.dashboard_stats()
    await update.effective_message.reply_text(f"Aktivitas tercatat: {s['deliveries']} pengiriman berhasil; pengguna aktif 30 hari: {s['active_users']}.")


async def logs(update, context):
    if await _deny(update): return
    await update.effective_message.reply_text("Ringkasan log tidak tersedia: logging saat ini diarahkan ke stdout hosting. Periksa console hosting untuk detail error.")


async def botinfo(update, context):
    if await _deny(update): return
    import bot
    await update.effective_message.reply_text(f"SIN - FILE SHARE\nPython {os.sys.version.split()[0]}\nPTB 22.8\nAdmin terkonfigurasi: {len(bot.ADMIN_IDS)}\nForce Subscribe: {len(db.list_required_channels())} channel\nMaintenance: {db.get_setting('maintenance','OFF')}\nBatch limit: {db.get_setting('batch_limit','20')}")


async def setwelcome(update, context):
    if await _deny(update): return
    value = " ".join(context.args).strip()
    if not value:
        await update.effective_message.reply_text("Format: /setwelcome <TEKS WELCOME>"); return
    db.set_setting("welcome_text", value)
    await update.effective_message.reply_text("Teks welcome berhasil diperbarui. Tiga tombol layanan tetap ditampilkan.")


async def getwelcome(update, context):
    if await _deny(update): return
    await update.effective_message.reply_text(db.get_setting("welcome_text") or "Halo, selamat datang di XUAN-FILESHARE!")


async def setmaintenance(update, context):
    if await _deny(update): return
    if not context.args or context.args[0].upper() not in {"ON","OFF"}:
        await update.effective_message.reply_text("Format: /setmaintenance <ON/OFF>"); return
    db.set_setting("maintenance", context.args[0].upper())
    await update.effective_message.reply_text("Maintenance " + context.args[0].upper())


async def setlogchannel(update, context):
    if await _deny(update): return
    if not context.args or not context.args[0].lstrip("-").isdigit():
        await update.effective_message.reply_text("Format: /setlogchannel <CHAT_ID>"); return
    db.set_setting("log_channel", context.args[0])
    await update.effective_message.reply_text("Log channel ID disimpan. Pengiriman log otomatis belum diaktifkan pada logger saat ini.")


async def backup(update, context):
    if await _deny(update): return
    target = os.getenv("SIN_BACKUP_PATH", "data/backups")
    os.makedirs(target, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = os.path.join(target, f"sin-fileshare-{stamp}.sqlite3")
    try:
        src = sqlite3.connect(db.DB_PATH)
        dst = sqlite3.connect(path)
        with dst:
            src.backup(dst)
        dst.close(); src.close()
        await update.effective_message.reply_document(open(path, "rb"), filename=os.path.basename(path), caption="Database backup selesai.")
    except Exception:
        import logging
        logging.exception("Database backup failed")
        await update.effective_message.reply_text("Backup gagal. Periksa log hosting dan kapasitas disk.")


async def dbstats(update, context):
    if await _deny(update): return
    info = db.database_stats()
    size = os.path.getsize(info["path"]) if os.path.exists(info["path"]) else 0
    await update.effective_message.reply_text(f"Database: SQLite\nPath: {info['path']}\nUkuran file utama: {_human_bytes(size)}\nIntegrity: {info['integrity']}\nTabel: {', '.join(info['tables'])}")


async def dbcheck(update, context):
    if await _deny(update): return
    await update.effective_message.reply_text("SQLite integrity_check: " + db.database_stats()["integrity"])


async def health(update, context):
    if await _deny(update): return
    info = db.database_stats()
    await update.effective_message.reply_text(f"Health: {'OK' if info['integrity']=='ok' else 'WARNING'}\nDatabase: {info['integrity']}\nPython process: alive")


async def broadcast(update, context):
    if await _deny(update): return
    payload = " ".join(context.args).strip()
    if not payload:
        await update.effective_message.reply_text("Format saat ini: /broadcast <TEKS>. Broadcast media dengan caption belum diaktifkan.")
        return
    from sin_fileshare_db import connection
    with connection() as conn:
        ids = [r[0] for r in conn.execute("SELECT user_id FROM users WHERE is_banned=0").fetchall()]
        cur = conn.execute("INSERT INTO broadcast_runs(admin_id,total) VALUES(?,?)", (update.effective_user.id, len(ids)))
        run_id = cur.lastrowid
        conn.executemany("INSERT INTO broadcast_recipients(run_id,user_id) VALUES(?,?)", [(run_id, uid) for uid in ids])
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("KONFIRMASI KIRIM", callback_data=f"broadcast_confirm:{run_id}"), InlineKeyboardButton("BATAL", callback_data=f"broadcast_cancel:{run_id}")]])
    await update.effective_message.reply_text(f"Konfirmasi broadcast teks ke {len(ids)} pengguna?\n\n{payload}", reply_markup=kb)
    context.application.bot_data[f"broadcast:{run_id}"] = payload


async def broadcast_cancel(update, context):
    q = update.callback_query
    if not _admin(update):
        await q.answer("Khusus admin", show_alert=True); return
    await q.answer()
    run_id = int(q.data.split(":")[1])
    with db.connection() as conn:
        conn.execute("UPDATE broadcast_runs SET status='cancelled',finished_at=CURRENT_TIMESTAMP WHERE id=? AND status='running'", (run_id,))
    context.application.bot_data.pop(f"broadcast:{run_id}", None)
    await q.edit_message_text("Broadcast dibatalkan.")


async def broadcast_confirm(update, context):
    q = update.callback_query
    if not _admin(update):
        await q.answer("Khusus admin", show_alert=True); return
    await q.answer("Broadcast dimulai.")
    run_id = int(q.data.split(":")[1])
    payload = context.application.bot_data.pop(f"broadcast:{run_id}", None)
    if not payload:
        await q.edit_message_text("Data broadcast tidak tersedia; buat ulang."); return
    from sin_fileshare_db import connection
    with connection() as conn:
        ids = [r[0] for r in conn.execute("SELECT user_id FROM broadcast_recipients WHERE run_id=? AND status='pending'", (run_id,)).fetchall()]
    ok = failed = 0
    cancelled = False
    for uid in ids:
        with connection() as conn:
            state = conn.execute("SELECT status FROM broadcast_runs WHERE id=?", (run_id,)).fetchone()
        if not state or state["status"] != "running":
            cancelled = True
            break
        try:
            await context.bot.send_message(uid, payload)
            ok += 1
            with connection() as conn: conn.execute("UPDATE broadcast_recipients SET status='sent' WHERE run_id=? AND user_id=?", (run_id,uid))
        except RetryAfter as wait:
            await asyncio.sleep(float(wait.retry_after) + 1)
            try:
                await context.bot.send_message(uid, payload)
                ok += 1
                with connection() as conn: conn.execute("UPDATE broadcast_recipients SET status='sent' WHERE run_id=? AND user_id=?", (run_id,uid))
            except TelegramError:
                failed += 1
                with connection() as conn: conn.execute("UPDATE broadcast_recipients SET status='failed' WHERE run_id=? AND user_id=?", (run_id,uid))
        except TelegramError:
            failed += 1
            with connection() as conn: conn.execute("UPDATE broadcast_recipients SET status='failed' WHERE run_id=? AND user_id=?", (run_id,uid))
        await asyncio.sleep(0.05)
    with connection() as conn:
        conn.execute("UPDATE broadcast_runs SET success=?,failed=?,status=?,finished_at=CURRENT_TIMESTAMP WHERE id=? AND status='running'",
                     (ok,failed,"cancelled" if cancelled else "completed",run_id))
    await q.edit_message_text(f"Broadcast {'dibatalkan' if cancelled else 'selesai'}. Berhasil: {ok}; gagal: {failed}.")


async def cancelbroadcast(update, context):
    if await _deny(update): return
    with db.connection() as conn:
        row = conn.execute("SELECT id FROM broadcast_runs WHERE status='running' ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            conn.execute("UPDATE broadcast_runs SET status='cancelled',finished_at=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
    context.application.bot_data.pop(f"broadcast:{row['id']}", None) if row else None
    await update.effective_message.reply_text("Broadcast dibatalkan." if row else "Tidak ada broadcast berjalan.")


async def broadcaststats(update, context):
    if await _deny(update): return
    with db.connection() as conn:
        r = conn.execute("SELECT * FROM broadcast_runs ORDER BY id DESC LIMIT 1").fetchone()
    if not r:
        await update.effective_message.reply_text("Belum ada riwayat broadcast."); return
    await update.effective_message.reply_text(f"Broadcast #{r['id']}\nStatus: {r['status']}\nTotal: {r['total']}\nBerhasil: {r['success']}\nGagal: {r['failed']}")


def register(app):
    commands = {
        "users": users, "userinfo": userinfo, "ban": ban, "unban": unban,
        "banned": banned, "userstats": userstats, "files": files, "fileinfo": fileinfo,
        "searchfile": searchfile, "deletefile": deletefile, "storage": storage_info,
        "cleanup": cleanup, "batches": batches, "batchinfo": batchinfo,
        "deletebatch": deletebatch, "searchbatch": searchbatch, "batch_stats": batch_stats,
        "setbatchlimit": setbatchlimit, "stats": stats, "uptime": uptime, "ping": ping,
        "system": system_info, "activity": activity, "logs": logs, "botinfo": botinfo,
        "setwelcome": setwelcome, "getwelcome": getwelcome, "setmaintenance": setmaintenance,
        "setlogchannel": setlogchannel, "backup": backup, "dbstats": dbstats,
        "dbcheck": dbcheck, "health": health, "broadcast": broadcast,
        "broadcaststats": broadcaststats, "cancelbroadcast": cancelbroadcast,
    }
    for name, callback in commands.items():
        app.add_handler(CommandHandler(name, callback))
    app.add_handler(CallbackQueryHandler(admin_confirm, pattern=r"^adm_(?:del_file:|del_batch:|cancel$)"))
    app.add_handler(CallbackQueryHandler(broadcast_confirm, pattern=r"^broadcast_confirm:"))
    app.add_handler(CallbackQueryHandler(broadcast_cancel, pattern=r"^broadcast_cancel:"))
