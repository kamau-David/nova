from dotenv import load_dotenv

load_dotenv()

import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import actions, brain, chats, codebase, coach, db, tutor
from .scheduler import scheduler

STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app):
    db.init()
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Nova", lifespan=lifespan)

# Nova can now read and write files in your projects, so other websites open in your browser must not be able
# to talk to it. Only requests addressed to these host names are answered (this blocks DNS-rebinding attacks),
# and state-changing requests that come from another site's page are refused.
ALLOWED_HOSTS = [h.strip() for h in os.getenv("NOVA_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


@app.middleware("http")
async def refuse_cross_site_writes(request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).hostname not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "Cross-site request blocked"}, status_code=403)
    return await call_next(request)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    chat_id: int | None = None


class ChatTitleIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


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


class ProjectIn(BaseModel):
    name: str = Field(default="", max_length=60)
    path: str = Field(min_length=1, max_length=500)


class AnalyzeIn(BaseModel):
    project_id: int
    paths: list[str] = Field(min_length=1, max_length=8)
    mode: Literal["explain", "bugs", "review", "tests", "ask"]
    question: str = Field(default="", max_length=2000)


class ProposeIn(BaseModel):
    project_id: int
    paths: list[str] = Field(min_length=1, max_length=8)
    instruction: str = Field(min_length=3, max_length=2000)


Level = Literal["beginner", "intermediate", "advanced"]


class TopicIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    level: Level = "beginner"


class LevelIn(BaseModel):
    level: Level


class ExplainIn(BaseModel):
    mode: Literal["explain", "simpler", "deeper"] = "explain"


class QuizIn(BaseModel):
    count: int = Field(default=10, ge=3, le=20)


class AnswerIn(BaseModel):
    question_id: int
    choice: int = Field(ge=0, le=3)
    retry: bool = False


def _tutor(fn, *args, **kwargs):
    """Run a tutor function and turn its errors into HTTP errors."""
    try:
        return fn(*args, **kwargs)
    except tutor.NotFound as e:
        raise HTTPException(404, str(e))
    except tutor.Conflict as e:
        raise HTTPException(409, str(e))
    except tutor.AIError as e:
        raise HTTPException(502, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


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


@app.get("/api/chats")
def list_chats():
    return chats.list_all()


@app.post("/api/chats")
def new_chat():
    return {"id": chats.create()}


@app.put("/api/chats/{chat_id}")
def rename_chat(chat_id: int, body: ChatTitleIn):
    try:
        chats.rename(chat_id, body.title)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: int):
    try:
        chats.delete(chat_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.get("/api/history")
def history(chat_id: int | None = None):
    if chat_id is None:
        chat_id = chats.latest_id()
    elif not chats.exists(chat_id):
        raise HTTPException(404, "Chat not found")
    with db.conn() as c:
        rows = c.execute(
            "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 50", (chat_id,)
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


@app.post("/api/chat")
def chat(body: ChatIn):
    chat_id = body.chat_id if body.chat_id is not None else chats.latest_id()
    try:
        return brain.chat(body.message, chat_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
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


@app.get("/api/code/projects")
def code_projects():
    return codebase.list_projects()


@app.post("/api/code/projects")
def code_add_project(body: ProjectIn):
    return {"id": _tutor(codebase.add_project, body.name, body.path)}


@app.delete("/api/code/projects/{project_id}")
def code_remove_project(project_id: int):
    _tutor(codebase.remove_project, project_id)
    return {"ok": True}


@app.get("/api/code/projects/{project_id}/files")
def code_files(project_id: int):
    return {"files": _tutor(codebase.list_files, project_id)}


@app.post("/api/code/analyze")
def code_analyze(body: AnalyzeIn):
    return {"text": _tutor(codebase.analyze, body.project_id, body.paths, body.mode, body.question)}


@app.post("/api/code/propose")
def code_propose(body: ProposeIn):
    return {"change": _tutor(codebase.propose, body.project_id, body.paths, body.instruction)}


@app.get("/api/code/changes")
def code_changes(project_id: int | None = None):
    return {"changes": codebase.list_changes(project_id)}


@app.get("/api/code/changes/{change_id}")
def code_change(change_id: int):
    return {"change": _tutor(codebase.get_change, change_id)}


@app.post("/api/code/changes/{change_id}/apply")
def code_apply(change_id: int):
    return {"change": _tutor(codebase.apply_change, change_id)}


@app.post("/api/code/changes/{change_id}/reject")
def code_reject(change_id: int):
    _tutor(codebase.reject_change, change_id)
    return {"ok": True}


@app.post("/api/code/changes/{change_id}/undo")
def code_undo(change_id: int):
    return {"change": _tutor(codebase.undo_change, change_id)}


@app.get("/api/tutor")
def tutor_overview():
    return tutor.overview()


@app.post("/api/topics")
def add_topic(body: TopicIn):
    return {"id": _tutor(tutor.add_topic, body.name, body.level)}


@app.get("/api/topics/{topic_id}")
def topic_detail(topic_id: int):
    return _tutor(tutor.detail, topic_id)


@app.put("/api/topics/{topic_id}")
def set_topic_level(topic_id: int, body: LevelIn):
    _tutor(tutor.set_level, topic_id, body.level)
    return {"ok": True}


@app.delete("/api/topics/{topic_id}")
def delete_topic(topic_id: int):
    _tutor(tutor.delete_topic, topic_id)
    return {"ok": True}


@app.post("/api/topics/{topic_id}/explain")
def explain_topic(topic_id: int, body: ExplainIn):
    return {"text": _tutor(tutor.explain, topic_id, body.mode)}


@app.post("/api/topics/{topic_id}/quiz")
def start_quiz(topic_id: int, body: QuizIn):
    return {"questions": _tutor(tutor.pick_quiz, topic_id, body.count)}


@app.post("/api/topics/{topic_id}/mistakes")
def topic_mistakes(topic_id: int):
    return {"text": _tutor(tutor.explain_mistakes, topic_id)}


@app.post("/api/topics/{topic_id}/chat")
def topic_chat(topic_id: int):
    return {"id": _tutor(tutor.open_chat, topic_id)}


@app.get("/api/review")
def review(topic_id: int | None = None, limit: int = 20):
    return {"questions": _tutor(tutor.due_questions, topic_id, limit)}


@app.post("/api/answer")
def answer_question(body: AnswerIn):
    return _tutor(tutor.answer, body.question_id, body.choice, body.retry)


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
