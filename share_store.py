"""Atomic FileShare policy and item journal. No Telegram I/O under a write lock."""
import re
import secrets
import time

import codex_fileshare as codec
import sin_fileshare_db as db
import sin_runtime

INVALID = "Tautan tidak tersedia."
LIMIT = "Batas akses tercapai atau pengiriman masih berlangsung."
EXPIRED = "⌛ Tautan kedaluwarsa. Silakan hubungi pemilik tautan."
DENIED = "🔒 Akses ditolak."
STALE = "Kebijakan berubah. Buka kembali tautan."
RESTRICTED = "(revoked=1 OR expires IS NOT NULL OR cap IS NOT NULL OR digest IS NOT NULL)"


class Denied(Exception):
    pass


def now():
    return int(time.time())


def row(c, code):
    link = c.execute("SELECT * FROM share_links WHERE code=?", (code,)).fetchone()
    if not link or link["kind"] == "item":
        raise Denied(INVALID)
    return dict(link)


def resolve(token, channel):
    """Canonicalize aliases, including padded/noncanonical legacy encodings."""
    if not re.fullmatch(r"[\w-]{1,64}={0,2}", token, re.ASCII):
        raise Denied(INVALID)
    with db.connection() as c:
        if c.execute("SELECT 1 FROM share_links WHERE code=?", (token,)).fetchone():
            return row(c, token)
        try:
            ids = codec.parse_message_link(token, channel)
        except ValueError:
            raise Denied(INVALID) from None
        if not ids or max(ids) > 2147483647:
            raise Denied(INVALID)
        if len(ids) == 1:
            source = c.execute("""SELECT code,kind FROM shared_files JOIN share_links USING(code) WHERE storage_chat_id=?
                                  AND storage_message_id=?""", (str(channel), ids[0])).fetchone()
            if source:
                if source["kind"] in ("item", "upload"):
                    raise Denied(INVALID)
                return row(c, source[0])
            code = codec.build_message_link(ids[0], channel)
        else:
            code = codec.build_range_link(ids[0], ids[-1], channel)
        c.execute("""INSERT OR IGNORE INTO share_links(code,kind,low_id,high_id)
                     VALUES(?,'codex',?,?)""", (code, min(ids), max(ids)))
        return row(c, code)


def check(c, code, uid, revision, channel, sid=None):
    link = row(c, code)
    if link["revoked"]:
        raise Denied("Tautan dinonaktifkan.")
    if link["expires"] is not None and link["expires"] <= now():
        raise Denied(EXPIRED)
    if link["revision"] != revision:
        raise Denied(STALE)
    if c.execute("SELECT 1 FROM users WHERE user_id=? AND is_banned=1", (uid,)).fetchone():
        raise Denied(DENIED)
    if link["kind"] == "batch":
        if not c.execute("SELECT 1 FROM batches WHERE token=? AND status='active'", (code,)).fetchone():
            raise Denied(INVALID)
    elif link["kind"] == "codex":
        lo, hi = link["low_id"], link["high_id"]
        ids = codec.parse_message_link(code, channel)
        if not ids or min(ids) != lo or max(ids) != hi:
            raise Denied(INVALID)
        # A constructed range must never expose private batch items or a protected source.
        if c.execute(f"""SELECT 1 FROM shared_files f JOIN share_links l USING(code)
                        WHERE storage_chat_id=? AND storage_message_id BETWEEN ? AND ?
                        AND (kind IN ('item','upload') OR {RESTRICTED}) LIMIT 1""", (str(channel), lo, hi)).fetchone():
            raise Denied(INVALID)
        if c.execute(f"""SELECT 1 FROM share_links WHERE low_id<=? AND high_id>=?
                         AND code<>? AND {RESTRICTED} LIMIT 1""", (hi, lo, code)).fetchone():
            raise Denied(INVALID)
    elif link["kind"] == "file":
        if c.execute(f"""SELECT 1 FROM shared_files f JOIN share_links l
                        ON f.storage_message_id BETWEEN l.low_id AND l.high_id
                        WHERE f.code=? AND storage_chat_id=? AND {RESTRICTED} LIMIT 1""",
                     (code, str(channel))).fetchone():
            raise Denied(INVALID)
    # Before V1.2 a batch item could also be addressed via a computed channel
    # link. Block alternative entry points once its batch is restricted.
    if link["kind"] in ("file", "codex"):
        if link["kind"] == "file":
            source_filter, args = "f.code=?", (code,)
        else:
            source_filter, args = "f.storage_chat_id=? AND f.storage_message_id BETWEEN ? AND ?", (str(channel), lo, hi)
        if c.execute(f"""SELECT 1 FROM shared_files f JOIN batch_items bi ON bi.file_code=f.code
                     JOIN batches b USING(batch_id) JOIN share_links l ON l.code=b.token
                     WHERE {source_filter} AND {RESTRICTED} LIMIT 1""", args).fetchone():
            raise Denied(INVALID)
    session = None
    if sid:
        session = c.execute("SELECT * FROM share_sessions WHERE sid=? AND uid=? AND code=?",
                            (sid, uid, code)).fetchone()
        if not session:
            raise Denied(DENIED)
    if link["cap"] is not None and not (session and session["counted"]):
        held = c.execute("SELECT COUNT(*) FROM share_sessions WHERE code=? AND held=1", (code,)).fetchone()[0]
        if link["hits"] + held - int(bool(session and session["held"])) >= link["cap"]:
            raise Denied(LIMIT)
    return link


def reserve(code, uid, request, revision, channel, sid=None):
    with db.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        link = check(c, code, uid, revision, channel, sid)
        if sid:
            if not c.execute("""SELECT 1 FROM delivery_events WHERE sid=? AND
                    state IN ('PENDING','FAILED','RETRY_PENDING') AND attempts<3""", (sid,)).fetchone():
                raise Denied("Tidak ada file yang aman untuk dicoba lagi.")
            c.execute("UPDATE share_sessions SET held=1-counted WHERE sid=?", (sid,))
            return sid
        sid = secrets.token_urlsafe(12)
        if not c.execute("""INSERT OR IGNORE INTO share_sessions(sid,code,uid,request,created)
                            VALUES(?,?,?,?,?)""", (sid, code, uid, request, now())).rowcount:
            raise Denied("Permintaan sudah diproses.")
        batch_id = None
        if link["kind"] == "batch":
            batch_id = c.execute("SELECT batch_id FROM batches WHERE token=?", (code,)).fetchone()[0]
            files = [r[0] for r in c.execute(
                "SELECT file_code FROM batch_items WHERE batch_id=? ORDER BY position", (batch_id,))]
        elif link["kind"] == "codex":
            files = [str(i) for i in codec.parse_message_link(code, channel)]
        else:
            files = [code]
        if not files:
            raise Denied(INVALID)
        c.executemany("""INSERT INTO delivery_events(user_id,file_code,batch_id,success,sid,position,state)
                         VALUES(?,?,?,0,?,?,'PENDING')""",
                      ((uid, f, batch_id, sid, i) for i, f in enumerate(files)))
        return sid


def claim(sid, uid, code, revision, channel, position):
    with db.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        link = check(c, code, uid, revision, channel, sid)
        event = c.execute("SELECT * FROM delivery_events WHERE sid=? AND position=?", (sid, position)).fetchone()
        if not event or event["state"] not in ("PENDING", "FAILED", "RETRY_PENDING") or event["attempts"] >= 3:
            return
        if event["retry_at"] > now():
            raise Denied("Telegram meminta jeda. Coba lagi nanti.")
        if link["kind"] == "codex":
            item = dict(storage_chat_id=channel, storage_message_id=int(event["file_code"]))
        else:
            item = c.execute("SELECT * FROM shared_files WHERE code=?", (event["file_code"],)).fetchone()
        c.execute("""UPDATE delivery_events SET attempts=attempts+1,state='PROCESSING'
                     WHERE id=?""", (event["id"],))
        return dict(event), dict(item) if item else None


def finish(event, state, delay, mid=None, error=None, wait=0):
    with db.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("""UPDATE delivery_events SET state=?,message_id=?,success=?,error=?,retry_at=?,
                     created_at=CURRENT_TIMESTAMP WHERE id=? AND state='PROCESSING'""",
                     (state, mid, int(state == "DELIVERED"), error, now()+wait, event["id"])).rowcount:
            return
        if state == "DELIVERED":
            sid = event["sid"]
            if c.execute("UPDATE share_sessions SET counted=1,held=0 WHERE sid=? AND counted=0", (sid,)).rowcount:
                c.execute("""UPDATE share_links SET hits=hits+1,last_hit=?
                          WHERE code=(SELECT code FROM share_sessions WHERE sid=?)""", (now(), sid))
                if event["batch_id"]:
                    c.execute("UPDATE batches SET access_count=access_count+1 WHERE batch_id=?", (event["batch_id"],))
            sin_runtime.schedule_delivery(c, event["user_id"], mid, delay)


def release(sid):
    with db.connection() as c:
        c.execute("""UPDATE share_sessions SET held=0 WHERE sid=? AND NOT EXISTS
                     (SELECT 1 FROM delivery_events WHERE sid=? AND state IN ('PROCESSING','UNKNOWN'))""", (sid, sid))


def recover():
    with db.connection() as c:
        c.execute("UPDATE delivery_events SET state='UNKNOWN',error='restart' WHERE state='PROCESSING'")
        c.execute("""UPDATE share_sessions SET held=0 WHERE held=1 AND NOT EXISTS
                  (SELECT 1 FROM delivery_events e WHERE e.sid=share_sessions.sid AND state='UNKNOWN')""")


def authorize(link, uid):
    from bot import ADMIN_IDS
    if link["owner"] != uid and uid not in ADMIN_IDS:
        raise Denied(DENIED)


def change(code, uid, revision, command, value):
    columns = {"setexpire": "expires", "setlimit": "cap", "revoke": "revoked", "restore": "revoked"}
    with db.connection() as c:
        c.execute("BEGIN IMMEDIATE")
        link = row(c, code)
        authorize(link, uid)
        if revision != link["revision"]:
            raise Denied(STALE)
        if command in ("setpassword", "removepassword"):
            c.execute("UPDATE share_links SET salt=?, digest=?,revision=revision+1 WHERE code=?",
                      (*value, code))
        else:
            if command == "setexpire" and value:
                value += now()
            c.execute(f"UPDATE share_links SET {columns[command]}=?,revision=revision+1 WHERE code=?", (value, code))
        c.execute("INSERT INTO share_audit VALUES(?,?,?,?)", (uid, code, command, now()))
