"""Persistent SQLite storage for SIN - FILE SHARE.

Schema changes are additive so existing single-file links and channel settings remain valid.
"""
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.getenv("SIN_DB_PATH", "data/sin_fileshare.sqlite3")


@contextmanager
def connection():
    folder = os.path.dirname(DB_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    finally:
        conn.close()


def _columns(conn, table):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def backup_before_upgrade(version=12):
    """Single-process startup only. Never overwrite an earlier backup."""
    import tempfile
    if not os.path.isfile(DB_PATH) or not os.path.getsize(DB_PATH):
        return
    with connection() as src:
        marker = "district_quotes" if version==13 else "share_links"
        if src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (marker,)).fetchone():
            return
        fd, path = tempfile.mkstemp(prefix=f"pre-v{version}-", suffix=".sqlite3", dir=os.path.dirname(DB_PATH) or ".")
        os.close(fd)
        dest = sqlite3.connect(path)
        try:
            src.backup(dest, pages=256)
            if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup SQLite gagal diverifikasi")
        finally:
            dest.close()
        return path


def init_db():
    with connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS shared_files (
            code TEXT PRIMARY KEY, file_id TEXT NOT NULL, file_type TEXT NOT NULL,
            caption TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS required_channels (
            chat_id TEXT PRIMARY KEY, title TEXT NOT NULL, join_url TEXT NOT NULL,
            added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        # Additive migration for existing single-file records.
        for name, declaration in {
            "owner_id": "INTEGER", "file_name": "TEXT", "file_size": "INTEGER",
            "storage_message_id": "INTEGER", "storage_chat_id": "TEXT"
        }.items():
            if name not in _columns(conn, "shared_files"):
                conn.execute(f"ALTER TABLE shared_files ADD COLUMN {name} {declaration}")
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            is_banned INTEGER NOT NULL DEFAULT 0
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS batches (
            batch_id TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE,
            owner_id INTEGER NOT NULL, name TEXT, status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            access_count INTEGER NOT NULL DEFAULT 0
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS batch_items (
            batch_id TEXT NOT NULL REFERENCES batches(batch_id) ON DELETE CASCADE,
            position INTEGER NOT NULL, file_code TEXT NOT NULL REFERENCES shared_files(code),
            PRIMARY KEY(batch_id, position), UNIQUE(batch_id, file_code)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        # Remove only the retired custom-welcome value. Preserve every other
        # setting and all user, product, order, payment, and File Share records.
        conn.execute("""INSERT OR IGNORE INTO settings(key,value)
                        SELECT 'archive_welcome_message',value FROM settings WHERE key='welcome_message'""")
        conn.execute("DELETE FROM settings WHERE key='welcome_message'")
        conn.execute("""CREATE TABLE IF NOT EXISTS hub_reports (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, username TEXT, full_name TEXT,
            category TEXT NOT NULL, body TEXT NOT NULL, source_message_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            notified INTEGER NOT NULL DEFAULT 0, UNIQUE(user_id, source_message_id)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS pending_deletions (
            chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, due INTEGER NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(chat_id,message_id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pending_due ON pending_deletions(due)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_batch_file ON batch_items(file_code)")
        conn.execute("""CREATE TABLE IF NOT EXISTS delivery_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, file_code TEXT,
            batch_id TEXT, success INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS broadcast_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER NOT NULL,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, finished_at TEXT,
            total INTEGER NOT NULL DEFAULT 0, success INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'running'
        )""")
        for name, declaration in {
            "message": "TEXT",
            "target": "TEXT NOT NULL DEFAULT 'all'",
            "previewed": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if name not in _columns(conn, "broadcast_runs"):
                conn.execute(f"ALTER TABLE broadcast_runs ADD COLUMN {name} {declaration}")

        conn.execute("""CREATE TABLE IF NOT EXISTS broadcast_recipients (
            run_id INTEGER NOT NULL REFERENCES broadcast_runs(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            PRIMARY KEY(run_id, user_id)
        )""")

        if not _columns(conn, "share_links"):
            _upgrade_links(conn)


def _upgrade_links(conn):
    # All migration DDL and backfill are part of the caller's transaction.
    conn.execute("""CREATE TABLE share_links (
        code TEXT PRIMARY KEY, kind TEXT NOT NULL, owner INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP,
        expires INTEGER, cap INTEGER, hits INTEGER NOT NULL DEFAULT 0, last_hit INTEGER,
        revoked INTEGER NOT NULL DEFAULT 0, salt BLOB, digest BLOB, revision INTEGER NOT NULL DEFAULT 0,
        low_id INTEGER, high_id INTEGER)""")
    conn.execute("""INSERT INTO share_links(code,kind,owner,created)
                    SELECT code,'file',owner_id,created_at FROM shared_files""")
    conn.execute("""INSERT INTO share_links(code,kind,owner,created)
                    SELECT token,'batch',owner_id,created_at FROM batches""")
    conn.execute("""CREATE TABLE share_sessions (
        sid TEXT PRIMARY KEY, code TEXT NOT NULL, uid INTEGER NOT NULL, request TEXT NOT NULL,
        held INTEGER NOT NULL DEFAULT 1, counted INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL, UNIQUE(uid,code,request))""")
    conn.execute("""CREATE TABLE share_failures(code TEXT, uid INTEGER, at INTEGER)""")
    conn.execute("""CREATE TABLE share_audit(uid INTEGER, code TEXT, action TEXT, at INTEGER)""")
    for name, decl in (("sid","TEXT"), ("position","INTEGER"), ("state","TEXT"),
                       ("attempts","INTEGER DEFAULT 0"), ("message_id","INTEGER"),
                       ("retry_at","INTEGER DEFAULT 0"), ("error","TEXT")):
        conn.execute(f"ALTER TABLE delivery_events ADD COLUMN {name} {decl}")
    conn.execute("ALTER TABLE pending_deletions ADD COLUMN delivery INTEGER DEFAULT 0")
    conn.execute("CREATE INDEX share_owner ON share_links(owner,created)")
    conn.execute("CREATE INDEX share_range ON share_links(low_id,high_id) WHERE low_id IS NOT NULL")
    conn.execute("CREATE INDEX share_recent ON share_sessions(uid,created)")
    conn.execute("CREATE INDEX share_held ON share_sessions(code,held)")
    conn.execute("CREATE INDEX share_attempts ON share_failures(code,uid,at)")
    conn.execute("CREATE INDEX share_cleanup ON share_failures(at)")
    conn.execute("CREATE INDEX share_source ON shared_files(storage_chat_id,storage_message_id)")
    conn.execute("CREATE UNIQUE INDEX share_event ON delivery_events(sid,position)")
    conn.execute("CREATE INDEX share_status ON delivery_events(state,id)")
    conn.execute("""CREATE INDEX share_delivered ON delivery_events(user_id,message_id)
                    WHERE state='DELIVERED'""")
    conn.execute("CREATE INDEX share_top ON delivery_events(success,file_code)")
    conn.execute("CREATE INDEX share_due ON pending_deletions(delivery,due)")


def save_file(code, file_id, file_type, caption, owner_id=None, file_name=None, file_size=None,
              storage_message_id=None, storage_chat_id=None, *, kind="file"):
    with connection() as conn:
        conn.execute(
            """INSERT INTO shared_files(code,file_id,file_type,caption,owner_id,file_name,file_size,
               storage_message_id,storage_chat_id) VALUES(?,?,?,?,?,?,?,?,?)""",
            (code, file_id, file_type, caption, owner_id, file_name, file_size,
             storage_message_id, str(storage_chat_id) if storage_chat_id is not None else None),
        )
        conn.execute("INSERT INTO share_links(code,kind,owner) VALUES(?,?,?)", (code, kind, owner_id))


def get_file(code):
    with connection() as conn:
        row = conn.execute(
            "SELECT file_id,file_type,caption,file_name,file_size,owner_id,storage_message_id,storage_chat_id,created_at FROM shared_files WHERE code=?",
            (code,),
        ).fetchone()
        return dict(row) if row else None


def add_required_channel(chat_id, title, join_url):
    with connection() as conn:
        conn.execute(
            """INSERT INTO required_channels(chat_id,title,join_url) VALUES(?,?,?)
               ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, join_url=excluded.join_url""",
            (str(chat_id), title, join_url),
        )


def remove_required_channel(chat_id):
    with connection() as conn:
        cur = conn.execute("DELETE FROM required_channels WHERE chat_id=?", (str(chat_id),))
        return cur.rowcount > 0


def list_required_channels():
    with connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT chat_id,title,join_url FROM required_channels ORDER BY added_at,chat_id"
        ).fetchall()]


def register_user(user):
    if not user:
        return
    with connection() as conn:
        conn.execute(
            """INSERT INTO users(user_id,username,first_name) VALUES(?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET username=excluded.username,
               first_name=excluded.first_name,last_seen=CURRENT_TIMESTAMP""",
            (user.id, getattr(user, "username", None), getattr(user, "first_name", None)),
        )


def get_user(user_id):
    with connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id=?", (int(user_id),)).fetchone()
        return dict(row) if row else None


def list_users(limit=20, offset=0, banned=None):
    sql = "SELECT * FROM users"
    args = []
    if banned is not None:
        sql += " WHERE is_banned=?"
        args.append(int(bool(banned)))
    sql += " ORDER BY first_seen DESC LIMIT ? OFFSET ?"
    args.extend([int(limit), int(offset)])
    with connection() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def set_user_banned(user_id, banned):
    with connection() as conn:
        cur = conn.execute("UPDATE users SET is_banned=? WHERE user_id=?",
                           (int(bool(banned)), int(user_id)))
        return cur.rowcount > 0


def user_counts():
    with connection() as conn:
        row = conn.execute("""SELECT COUNT(*) total,
            SUM(CASE WHEN last_seen >= datetime('now','-30 days') THEN 1 ELSE 0 END) active,
            SUM(is_banned) banned FROM users""").fetchone()
        return dict(row)


def save_batch(batch_id, token, owner_id, file_codes, name=None):
    if not file_codes:
        raise ValueError("Batch cannot be empty")
    with connection() as conn:
        conn.execute("INSERT INTO batches(batch_id,token,owner_id,name) VALUES(?,?,?,?)",
                     (batch_id, token, int(owner_id), name))
        conn.execute("INSERT INTO share_links(code,kind,owner) VALUES(?, 'batch', ?)", (token, owner_id))
        conn.executemany(
            "INSERT INTO batch_items(batch_id,position,file_code) VALUES(?,?,?)",
            [(batch_id, i, code) for i, code in enumerate(file_codes, 1)],
        )


def get_batch_by_token(token):
    with connection() as conn:
        batch = conn.execute("SELECT * FROM batches WHERE token=? AND status='active'",
                             (token,)).fetchone()
        if not batch:
            return None
        result = dict(batch)
        result["files"] = [dict(row) for row in conn.execute(
            """SELECT f.*, bi.position FROM batch_items bi
               JOIN shared_files f ON f.code=bi.file_code
               WHERE bi.batch_id=? ORDER BY bi.position""", (result["batch_id"],)
        ).fetchall()]
        return result


def get_batch(batch_id):
    with connection() as conn:
        batch = conn.execute("SELECT * FROM batches WHERE batch_id=?", (batch_id,)).fetchone()
        if not batch:
            return None
        result = dict(batch)
        result["files"] = [dict(row) for row in conn.execute(
            """SELECT f.*, bi.position FROM batch_items bi
               JOIN shared_files f ON f.code=bi.file_code
               WHERE bi.batch_id=? ORDER BY bi.position""", (batch_id,)
        ).fetchall()]
        return result


def list_batches(limit=20, offset=0, query=None):
    sql = "SELECT b.*, COUNT(bi.file_code) file_count FROM batches b LEFT JOIN batch_items bi ON bi.batch_id=b.batch_id"
    args = []
    if query:
        sql += " WHERE b.batch_id LIKE ? OR b.name LIKE ? OR b.token LIKE ?"
        args.extend([f"%{query}%"] * 3)
    sql += " GROUP BY b.batch_id ORDER BY b.created_at DESC LIMIT ? OFFSET ?"
    args.extend([int(limit), int(offset)])
    with connection() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def count_batch_files(batch_id):
    with connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM batch_items WHERE batch_id=?", (batch_id,)).fetchone()[0]


def deactivate_batch(batch_id):
    with connection() as conn:
        cur = conn.execute("UPDATE batches SET status='deleted' WHERE batch_id=? AND status='active'",
                           (batch_id,))
        return cur.rowcount > 0


def record_batch_access(batch_id):
    with connection() as conn:
        conn.execute("UPDATE batches SET access_count=access_count+1 WHERE batch_id=?", (batch_id,))


def record_delivery(user_id, file_code=None, batch_id=None, success=True):
    with connection() as conn:
        conn.execute(
            "INSERT INTO delivery_events(user_id,file_code,batch_id,success) VALUES(?,?,?,?)",
            (user_id, file_code, batch_id, int(bool(success))),
        )


def get_setting(key, default=None):
    with connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with connection() as conn:
        conn.execute(
            """INSERT INTO settings(key,value) VALUES(?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=CURRENT_TIMESTAMP""",
            (key, str(value)),
        )


def dashboard_stats():
    with connection() as conn:
        return {
            "users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "active_users": conn.execute("SELECT COUNT(*) FROM users WHERE last_seen>=datetime('now','-30 days')").fetchone()[0],
            "files": conn.execute("SELECT COUNT(*) FROM shared_files").fetchone()[0],
            "batches": conn.execute("""SELECT COUNT(*) FROM batches b JOIN share_links l ON b.token=l.code
                WHERE b.status='active' AND l.revoked=0 AND (expires IS NULL OR expires>unixepoch())
                AND (cap IS NULL OR hits<cap)""").fetchone()[0],
            "links": conn.execute("SELECT COUNT(*) FROM share_links WHERE kind!='item' AND revoked=0").fetchone()[0],
            "deliveries": conn.execute("SELECT COUNT(*) FROM delivery_events WHERE success=1").fetchone()[0],
            "storage_bytes": conn.execute("SELECT COALESCE(SUM(file_size),0) FROM shared_files").fetchone()[0],
        }


def database_stats():
    with connection() as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()]
        return {"integrity": integrity, "tables": tables, "path": DB_PATH}


def file_is_batch_referenced(code):
    with connection() as conn:
        return conn.execute("SELECT 1 FROM batch_items WHERE file_code=? LIMIT 1", (code,)).fetchone() is not None


def delete_file_if_unreferenced(code):
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        used = conn.execute("SELECT 1 FROM batch_items WHERE file_code=? LIMIT 1", (code,)).fetchone()
        if used:
            return False
        cur = conn.execute("DELETE FROM shared_files WHERE code=?", (code,))
        if cur.rowcount:
            conn.execute("DELETE FROM share_links WHERE code=?", (code,))
        return cur.rowcount > 0


def search_files(query, limit=20):
    with connection() as conn:
        return [dict(r) for r in conn.execute(
            """SELECT * FROM shared_files WHERE COALESCE(file_name,'') LIKE ?
               OR code LIKE ? OR COALESCE(caption,'') LIKE ?
               ORDER BY created_at DESC LIMIT ?""",
            (f"%{query}%", f"%{query}%", f"%{query}%", int(limit))
        ).fetchall()]
