import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime


def get_storage_dir():
    return os.path.join(
        os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
        "clipvault"
    )


DB_PATH = os.path.join(get_storage_dir(), "history.db")
IMAGE_DIR = os.path.join(get_storage_dir(), "images")
COLUMNS = "id, type, content, image_path, preview, timestamp, pinned"


@contextmanager
def connect():
    with closing(sqlite3.connect(DB_PATH, timeout=10)) as conn:
        with conn:
            yield conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute('''
            CREATE TABLE IF NOT EXISTS clips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,         -- 'text' or 'image'
                content TEXT,               -- text content
                image_path TEXT,            -- path to saved image
                preview TEXT,               -- short preview for display
                timestamp TEXT NOT NULL,
                pinned INTEGER DEFAULT 0
            )
        ''')


def add_clip(clip_type, content=None, image_path=None, preview=None):
    with connect() as conn:
        # Avoid duplicate consecutive entries
        last = conn.execute("SELECT content, image_path FROM clips ORDER BY id DESC LIMIT 1").fetchone()
        if last:
            if clip_type == 'text' and last[0] == content:
                return
            if clip_type == 'image' and last[1] == image_path:
                return
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO clips (type, content, image_path, preview, timestamp) VALUES (?, ?, ?, ?, ?)",
            (clip_type, content, image_path, preview or (content[:80] if content else "📷 Image"), timestamp)
        )


def get_clips(search="", limit=200):
    with connect() as conn:
        if search:
            pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            return conn.execute(
                f"SELECT {COLUMNS} FROM clips "
                "WHERE content LIKE ? ESCAPE '\\' OR preview LIKE ? ESCAPE '\\' "
                "ORDER BY pinned DESC, id DESC LIMIT ?",
                (pattern, pattern, limit)
            ).fetchall()
        return conn.execute(f"SELECT {COLUMNS} FROM clips ORDER BY pinned DESC, id DESC LIMIT ?", (limit,)).fetchall()


def toggle_pin(clip_id):
    with connect() as conn:
        conn.execute("UPDATE clips SET pinned = 1 - pinned WHERE id = ?", (clip_id,))


def _remove_unused_images(conn, paths):
    for path in set(p for p in paths if p):
        in_use = conn.execute("SELECT 1 FROM clips WHERE image_path = ? LIMIT 1", (path,)).fetchone()
        if in_use or os.path.dirname(os.path.abspath(path)) != os.path.abspath(IMAGE_DIR):
            continue
        for file in (path, os.path.join(IMAGE_DIR, "thumbs", os.path.basename(path))):
            try:
                os.remove(file)
            except FileNotFoundError:
                pass


def delete_clip(clip_id):
    with connect() as conn:
        paths = [r[0] for r in conn.execute("SELECT image_path FROM clips WHERE id = ?", (clip_id,))]
        conn.execute("DELETE FROM clips WHERE id = ?", (clip_id,))
        conn.commit()
        _remove_unused_images(conn, paths)


def clear_all():
    with connect() as conn:
        paths = [r[0] for r in conn.execute("SELECT image_path FROM clips WHERE pinned = 0")]
        conn.execute("DELETE FROM clips WHERE pinned = 0")
        conn.commit()
        _remove_unused_images(conn, paths)
