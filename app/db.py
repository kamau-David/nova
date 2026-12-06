import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "nova.db"


@contextmanager
def conn():
    DB_PATH.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS schedule (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                day INTEGER NOT NULL,            -- 0 = Monday ... 6 = Sunday
                start TEXT NOT NULL,             -- HH:MM (24h)
                end TEXT,
                title TEXT NOT NULL,
                notes TEXT,
                last_notified TEXT               -- YYYY-MM-DD of last reminder
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                created TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                seen INTEGER DEFAULT 0,
                created TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,              -- YYYY-MM-DD
                time TEXT NOT NULL,              -- HH:MM (24h)
                title TEXT NOT NULL,
                notes TEXT,
                notified INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS slot_log (
                slot_id INTEGER NOT NULL,
                date TEXT NOT NULL,              -- YYYY-MM-DD
                status TEXT,                     -- 'done', 'skipped' or NULL (no answer yet)
                nudged INTEGER DEFAULT 0,
                PRIMARY KEY (slot_id, date)
            );
            CREATE TABLE IF NOT EXISTS kv (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
