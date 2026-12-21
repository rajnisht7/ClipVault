import sqlite3
import os
from datetime import datetime

def get_storage_dir():
    return os.path.join(
        os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
        "clipvault"
    )

DB_PATH = os.path.join(get_storage_dir(), "history.db")
IMAGE_DIR = os.path.join(get_storage_dir(), "images")


def connect():
    return sqlite3.connect(DB_PATH, timeout=10)


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = connect()
    conn.execute("PRAGMA journal_mode=WAL")
    c = conn.cursor()
    c.execute('''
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
    conn.commit()
    conn.close()

def add_clip(clip_type, content=None, image_path=None, preview=None):
    conn = connect()
    c = conn.cursor()
    # Avoid duplicate consecutive entries
    c.execute("SELECT content, image_path FROM clips ORDER BY id DESC LIMIT 1")
    last = c.fetchone()
    if last:
        if clip_type == 'text' and last[0] == content:
            conn.close()
            return
        if clip_type == 'image' and last[1] == image_path:
            conn.close()
            return
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    c.execute(
        "INSERT INTO clips (type, content, image_path, preview, timestamp) VALUES (?, ?, ?, ?, ?)",
        (clip_type, content, image_path, preview or (content[:80] if content else "📷 Image"), timestamp)
    )
    conn.commit()
    conn.close()

def get_clips(search="", limit=200):
    conn = connect()
    c = conn.cursor()
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        c.execute(
            "SELECT id, type, content, image_path, preview, timestamp, pinned FROM clips "
            "WHERE content LIKE ? ESCAPE '\\' OR preview LIKE ? ESCAPE '\\' "
            "ORDER BY pinned DESC, id DESC LIMIT ?",
            (pattern, pattern, limit)
        )
    else:
        c.execute(
            "SELECT id, type, content, image_path, preview, timestamp, pinned FROM clips ORDER BY pinned DESC, id DESC LIMIT ?",
            (limit,)
        )
    rows = c.fetchall()
    conn.close()
    return rows

def toggle_pin(clip_id):
    conn = connect()
    c = conn.cursor()
    c.execute("UPDATE clips SET pinned = 1 - pinned WHERE id = ?", (clip_id,))
    conn.commit()
    conn.close()

def _remove_unused_images(conn, paths):
    for path in set(p for p in paths if p):
        in_use = conn.execute("SELECT 1 FROM clips WHERE image_path = ? LIMIT 1", (path,)).fetchone()
        if in_use or os.path.dirname(os.path.abspath(path)) != os.path.abspath(IMAGE_DIR):
            continue
        try:
            os.remove(path)
        except FileNotFoundError:
            pass

def delete_clip(clip_id):
    conn = connect()
    c = conn.cursor()
    paths = [r[0] for r in c.execute("SELECT image_path FROM clips WHERE id = ?", (clip_id,))]
    c.execute("DELETE FROM clips WHERE id = ?", (clip_id,))
    conn.commit()
    _remove_unused_images(conn, paths)
    conn.close()

def clear_all():
    conn = connect()
    c = conn.cursor()
    paths = [r[0] for r in c.execute("SELECT image_path FROM clips WHERE pinned = 0")]
    c.execute("DELETE FROM clips WHERE pinned = 0")
    conn.commit()
    _remove_unused_images(conn, paths)
    conn.close()
