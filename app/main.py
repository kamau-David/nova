from dotenv import load_dotenv

load_dotenv()

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import brain, db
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
        return {"reply": brain.chat(body.message)}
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


@app.delete("/api/schedule/{slot_id}")
def delete_slot(slot_id: int):
    with db.conn() as c:
        c.execute("DELETE FROM schedule WHERE id=?", (slot_id,))
    return {"ok": True}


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
