"""Persistent SQLite storage for SIN - FILE SHARE."""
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


def init_db():
    with connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS shared_files (
            code TEXT PRIMARY KEY,
            file_id TEXT NOT NULL,
            file_type TEXT NOT NULL,
            caption TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS required_channels (
            chat_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            join_url TEXT NOT NULL,
            added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")


def save_file(code, file_id, file_type, caption):
    with connection() as conn:
        conn.execute(
            "INSERT INTO shared_files(code,file_id,file_type,caption) VALUES(?,?,?,?)",
            (code, file_id, file_type, caption),
        )


def get_file(code):
    with connection() as conn:
        row = conn.execute(
            "SELECT file_id,file_type,caption FROM shared_files WHERE code=?",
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
        cur = conn.execute(
            "DELETE FROM required_channels WHERE chat_id=?", (str(chat_id),)
        )
        return cur.rowcount > 0


def list_required_channels():
    with connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT chat_id,title,join_url FROM required_channels ORDER BY added_at,chat_id"
        ).fetchall()]
