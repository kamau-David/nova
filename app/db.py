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
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL DEFAULT 'New chat',
                created TEXT DEFAULT CURRENT_TIMESTAMP,
                updated TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS topics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                level TEXT NOT NULL DEFAULT 'beginner',
                notes TEXT,                      -- the latest explanation
                created TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic_id INTEGER NOT NULL,
                question TEXT NOT NULL,
                options TEXT NOT NULL,           -- JSON list of 4 strings
                answer INTEGER NOT NULL,         -- index of the correct option
                explanation TEXT,
                box INTEGER NOT NULL DEFAULT 0,  -- Leitner box 1-5 (0 = never answered)
                next_due TEXT,                   -- YYYY-MM-DD (NULL = never answered)
                n_seen INTEGER NOT NULL DEFAULT 0,
                n_right INTEGER NOT NULL DEFAULT 0,
                n_wrong INTEGER NOT NULL DEFAULT 0,
                last_seen TEXT,
                created TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_questions_topic ON questions(topic_id);
            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question_id INTEGER NOT NULL,
                chosen INTEGER NOT NULL,
                correct INTEGER NOT NULL,
                at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                path TEXT NOT NULL UNIQUE,
                created TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS code_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                status TEXT NOT NULL,            -- proposed, applied, rejected, undone
                instruction TEXT,
                summary TEXT,
                files TEXT NOT NULL,             -- JSON: path, kind, hashes, exact new bytes (base64)
                diff TEXT NOT NULL,
                created TEXT DEFAULT CURRENT_TIMESTAMP,
                decided TEXT
            );
            """
        )
        _migrate(c)


def _migrate(c):
    """Chats were added after v0.1: give existing messages a chat to live in (safe to run every start)."""
    cols = [r["name"] for r in c.execute("PRAGMA table_info(messages)")]
    if "chat_id" not in cols:
        c.execute("ALTER TABLE messages ADD COLUMN chat_id INTEGER")
    c.execute("CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, id)")
    orphans = c.execute("SELECT COUNT(*) AS n FROM messages WHERE chat_id IS NULL").fetchone()["n"]
    if orphans:
        row = c.execute("SELECT id FROM chats ORDER BY id LIMIT 1").fetchone()
        chat_id = row["id"] if row else c.execute("INSERT INTO chats(title) VALUES('Earlier chat')").lastrowid
        c.execute("UPDATE messages SET chat_id=? WHERE chat_id IS NULL", (chat_id,))
    if not c.execute("SELECT 1 FROM chats LIMIT 1").fetchone():
        c.execute("INSERT INTO chats(title) VALUES('New chat')")
