from dotenv import load_dotenv

load_dotenv()

from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import actions, brain, coach, db
from .scheduler import scheduler

STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app):
    db.init()
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Nova", lifespan=lifespan)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


class SlotIn(BaseModel):
    day: int = Field(ge=0, le=6)
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    title: str = Field(min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=500)


class ReminderIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    title: str = Field(min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=500)


class StatusIn(BaseModel):
    status: Literal["done", "skipped", "clear"]


def _check_date(d):
    try:
        datetime.strptime(d, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(422, "Invalid date")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/history")
def history():
    with db.conn() as c:
        rows = c.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT 50").fetchall()
    return [dict(r) for r in reversed(rows)]


@app.post("/api/chat")
def chat(body: ChatIn):
    try:
        return brain.chat(body.message)
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")


@app.get("/api/schedule")
def get_schedule():
    with db.conn() as c:
        rows = c.execute(
            "SELECT id, day, start, end, title, notes FROM schedule ORDER BY day, start"
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/schedule")
def add_slot(s: SlotIn):
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO schedule(day, start, end, title, notes) VALUES(?,?,?,?,?)",
            (s.day, s.start, s.end, s.title, s.notes),
        )
    return {"id": cur.lastrowid}


@app.put("/api/schedule/{slot_id}")
def edit_slot(slot_id: int, s: SlotIn):
    with db.conn() as c:
        cur = c.execute(
            "UPDATE schedule SET day=?, start=?, end=?, title=?, notes=?, last_notified=NULL WHERE id=?",
            (s.day, s.start, s.end, s.title, s.notes, slot_id),
        )
        coach.reset_today(c, slot_id)
    if cur.rowcount == 0:
        raise HTTPException(404, "Slot not found")
    return {"ok": True}


@app.delete("/api/schedule/{slot_id}")
def delete_slot(slot_id: int):
    with db.conn() as c:
        c.execute("DELETE FROM schedule WHERE id=?", (slot_id,))
    return {"ok": True}


@app.get("/api/reminders")
def get_reminders():
    today = datetime.now().strftime("%Y-%m-%d")
    with db.conn() as c:
        rows = c.execute(
            "SELECT id, date, time, title, notes, notified FROM reminders "
            "WHERE notified=0 OR date>=? ORDER BY date, time",
            (today,),
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/reminders")
def add_reminder(r: ReminderIn):
    _check_date(r.date)
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO reminders(date, time, title, notes) VALUES(?,?,?,?)",
            (r.date, r.time, r.title, r.notes),
        )
    return {"id": cur.lastrowid}


@app.put("/api/reminders/{rem_id}")
def edit_reminder(rem_id: int, r: ReminderIn):
    _check_date(r.date)
    with db.conn() as c:
        cur = c.execute(
            "UPDATE reminders SET date=?, time=?, title=?, notes=?, notified=0 WHERE id=?",
            (r.date, r.time, r.title, r.notes, rem_id),
        )
    if cur.rowcount == 0:
        raise HTTPException(404, "Reminder not found")
    return {"ok": True}


@app.delete("/api/reminders/{rem_id}")
def delete_reminder(rem_id: int):
    with db.conn() as c:
        c.execute("DELETE FROM reminders WHERE id=?", (rem_id,))
    return {"ok": True}


@app.post("/api/actions/apply")
def apply_action(a: actions.Action):
    if actions.missing(a):
        raise HTTPException(400, "Incomplete action")
    try:
        return actions.apply(a)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/today")
def today():
    return coach.today_payload(datetime.now())


@app.post("/api/today/{slot_id}/status")
def mark_slot(slot_id: int, body: StatusIn):
    try:
        coach.set_status(slot_id, body.status, datetime.now())
    except ValueError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.get("/api/briefing")
def briefing():
    return {"text": coach.build_briefing(datetime.now())}


@app.get("/api/notifications")
def notifications():
    with db.conn() as c:
        rows = c.execute("SELECT id, text FROM notifications WHERE seen=0 ORDER BY id").fetchall()
        c.execute("UPDATE notifications SET seen=1 WHERE seen=0")
    return [dict(r) for r in rows]


@app.get("/api/memory")
def get_memory():
    with db.conn() as c:
        rows = c.execute("SELECT id, text FROM memory ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


@app.delete("/api/memory/{mem_id}")
def delete_memory(mem_id: int):
    with db.conn() as c:
        c.execute("DELETE FROM memory WHERE id=?", (mem_id,))
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")
