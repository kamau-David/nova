"""Changes proposed by the model (weekly slots and one-off reminders).
Nothing is applied until the user approves."""
import json
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import coach, db

TIME = r"^([01]\d|2[0-3]):[0-5]\d$"
DATE = r"^\d{4}-\d{2}-\d{2}$"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
ACTION_TAG = re.compile(r"\[\[action:(.*?)\]\]", re.S)
FIELDS = ("day", "start", "end", "title", "notes")  # weekly slot fields
REM_FIELDS = ("date", "time", "title", "notes")  # one-off reminder fields


class Action(BaseModel):
    op: Literal["add", "update", "delete", "add_reminder", "update_reminder", "delete_reminder"]
    id: int | None = None
    day: int | None = Field(default=None, ge=0, le=6)
    start: str | None = Field(default=None, pattern=TIME)
    end: str | None = Field(default=None, pattern=TIME)
    date: str | None = Field(default=None, pattern=DATE)
    time: str | None = Field(default=None, pattern=TIME)
    title: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("date")
    @classmethod
    def real_date(cls, v):
        if v is not None:
            datetime.strptime(v, "%Y-%m-%d")  # e.g. 2026-02-31 raises ValueError
        return v


def missing(a):
    """True if the action lacks what it needs to run."""
    if a.op == "add":
        return a.day is None or not a.start or not a.title
    if a.op == "add_reminder":
        return not a.date or not a.time or not a.title
    return a.id is None


def extract(text):
    """Split model output into (clean text, list of valid Action objects)."""
    found = []
    for raw in ACTION_TAG.findall(text):
        try:
            a = Action.model_validate(json.loads(raw))
        except (ValueError, ValidationError):
            continue
        if not missing(a):
            found.append(a)
    return ACTION_TAG.sub("", text), found


def _slot(c, slot_id):
    return c.execute("SELECT * FROM schedule WHERE id=?", (slot_id,)).fetchone()


def _rem(c, rem_id):
    return c.execute("SELECT * FROM reminders WHERE id=?", (rem_id,)).fetchone()


def label(a):
    """Human-readable description for the approve button, or None if it can't apply."""
    if a.op == "add":
        span = f"{a.start}-{a.end}" if a.end else a.start
        return f"Add {DAYS[a.day]} {span}  {a.title}"
    if a.op == "add_reminder":
        return f"Add reminder {a.date} {a.time}  {a.title}"

    if a.op in ("update_reminder", "delete_reminder"):
        with db.conn() as c:
            row = _rem(c, a.id)
        if not row:
            return None
        cur = f"reminder {row['date']} {row['time']}  {row['title']}"
        if a.op == "delete_reminder":
            return f"Delete {cur}"
        changes = [f"{k} -> {getattr(a, k)}" for k in REM_FIELDS if getattr(a, k) is not None]
        return f"Change {cur}: " + ", ".join(changes)

    with db.conn() as c:
        row = _slot(c, a.id)
    if not row:
        return None
    cur = f"{DAYS[row['day']]} {row['start']}  {row['title']}"
    if a.op == "delete":
        return f"Delete {cur}"
    changes = []
    for k in FIELDS:
        v = getattr(a, k)
        if v is not None:
            changes.append(f"{k} -> {DAYS[v] if k == 'day' else v}")
    return f"Change {cur}: " + ", ".join(changes)


def apply(a):
    with db.conn() as c:
        if a.op == "add":
            cur = c.execute(
                "INSERT INTO schedule(day, start, end, title, notes) VALUES(?,?,?,?,?)",
                (a.day, a.start, a.end, a.title, a.notes),
            )
            return {"ok": True, "id": cur.lastrowid}
        if a.op == "add_reminder":
            cur = c.execute(
                "INSERT INTO reminders(date, time, title, notes) VALUES(?,?,?,?)",
                (a.date, a.time, a.title, a.notes),
            )
            return {"ok": True, "id": cur.lastrowid}

        if a.op in ("update_reminder", "delete_reminder"):
            if not _rem(c, a.id):
                raise ValueError("That reminder no longer exists")
            if a.op == "delete_reminder":
                c.execute("DELETE FROM reminders WHERE id=?", (a.id,))
                return {"ok": True}
            fields = {k: getattr(a, k) for k in REM_FIELDS if getattr(a, k) is not None}
            if not fields:
                raise ValueError("Nothing to change")
            fields["notified"] = 0  # let it fire again at the new time
            sets = ", ".join(f"{k}=?" for k in fields)  # keys come from the fixed list above
            c.execute(f"UPDATE reminders SET {sets} WHERE id=?", (*fields.values(), a.id))
            return {"ok": True}

        if not _slot(c, a.id):
            raise ValueError("That slot no longer exists")
        if a.op == "delete":
            c.execute("DELETE FROM schedule WHERE id=?", (a.id,))
            return {"ok": True}
        fields = {k: getattr(a, k) for k in FIELDS if getattr(a, k) is not None}
        if not fields:
            raise ValueError("Nothing to change")
        if "day" in fields or "start" in fields:
            fields["last_notified"] = None  # let the reminder fire again at the new time
        sets = ", ".join(f"{k}=?" for k in fields)  # keys come from the fixed list above
        c.execute(f"UPDATE schedule SET {sets} WHERE id=?", (*fields.values(), a.id))
        if {"day", "start", "end"} & fields.keys():
            coach.reset_today(c, a.id)  # forget today's unanswered check-in for the moved slot
        return {"ok": True}
