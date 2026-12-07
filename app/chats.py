"""Separate conversations. Each chat has its own message history; the schedule, reminders
and memory are shared by all chats."""
from . import db

DEFAULT_TITLE = "New chat"
MAX_TITLE = 80


def ensure_one(c):
    """Return the most recent chat id, creating a first chat if there are none."""
    row = c.execute("SELECT id FROM chats ORDER BY updated DESC, id DESC LIMIT 1").fetchone()
    if row:
        return row["id"]
    return c.execute("INSERT INTO chats(title) VALUES(?)", (DEFAULT_TITLE,)).lastrowid


def latest_id():
    with db.conn() as c:
        return ensure_one(c)


def exists(chat_id):
    with db.conn() as c:
        return c.execute("SELECT 1 FROM chats WHERE id=?", (chat_id,)).fetchone() is not None


def list_all():
    with db.conn() as c:
        ensure_one(c)
        rows = c.execute("SELECT id, title, updated FROM chats ORDER BY updated DESC, id DESC").fetchall()
    return [dict(r) for r in rows]


def create():
    """New chat. If an empty chat already exists it is reused, so repeated clicks do not pile up blanks."""
    with db.conn() as c:
        row = c.execute(
            "SELECT id FROM chats WHERE NOT EXISTS (SELECT 1 FROM messages m WHERE m.chat_id=chats.id) "
            "ORDER BY updated DESC, id DESC LIMIT 1"
        ).fetchone()
        if row:
            c.execute("UPDATE chats SET updated=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
            return row["id"]
        return c.execute("INSERT INTO chats(title) VALUES(?)", (DEFAULT_TITLE,)).lastrowid


def rename(chat_id, title):
    title = " ".join(title.split())[:MAX_TITLE]
    if not title:
        raise ValueError("Title cannot be empty")
    with db.conn() as c:
        cur = c.execute("UPDATE chats SET title=? WHERE id=?", (title, chat_id))
    if cur.rowcount == 0:
        raise LookupError("Chat not found")


def delete(chat_id):
    with db.conn() as c:
        if not c.execute("SELECT 1 FROM chats WHERE id=?", (chat_id,)).fetchone():
            raise LookupError("Chat not found")
        c.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
        c.execute("DELETE FROM chats WHERE id=?", (chat_id,))
        ensure_one(c)  # there is always at least one chat


def title_from(text):
    t = " ".join(text.split())
    return t if len(t) <= 40 else t[:37].rstrip() + "..."


def touch(c, chat_id, user_text):
    """After a message: bump the chat to the top and, if it is still untitled, name it from the message."""
    c.execute("UPDATE chats SET updated=CURRENT_TIMESTAMP WHERE id=?", (chat_id,))
    c.execute(
        "UPDATE chats SET title=? WHERE id=? AND title=?", (title_from(user_text), chat_id, DEFAULT_TITLE)
    )
