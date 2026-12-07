"""Daily-life coaching: what is happening now, done/skipped tracking, check-in nudges,
and the morning briefing. Everything here is plain logic (no model calls), so it is
fast, free and works even when the AI service is down."""
import os
from datetime import datetime, timedelta

from . import db
from .notify import notify

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DEFAULT_MIN = 60  # assumed length of a slot that has no end time
NUDGE_AFTER_MIN = 10  # ask for an update this long after a slot ends
NUDGE_MAX_LATE_MIN = 120  # do not nudge about slots that ended more than this long ago
BRIEF_LATEST_HOUR = 21  # a missed morning briefing is not sent after this hour
DEFAULT_BRIEFING = "07:00"


def _mins(hhmm):
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def end_of(slot):
    """Minutes since midnight when the slot ends (start + 60 min if it has no end)."""
    s = _mins(slot["start"])
    if slot["end"]:
        e = _mins(slot["end"])
        if e > s:
            return e
    return s + DEFAULT_MIN


def span(slot):
    return f"{slot['start']}-{slot['end']}" if slot["end"] else slot["start"]


def fmt_min(n):
    return f"{n} min" if n < 60 else f"{n // 60}h {n % 60:02d}m"


# ---------------------------------------------------------------- today

def today_view(now):
    """Today's slots with a state: done, skipped, now, upcoming, or pending
    (its time has passed and you have not said whether you did it)."""
    today = now.strftime("%Y-%m-%d")
    m = now.hour * 60 + now.minute
    with db.conn() as c:
        rows = c.execute(
            "SELECT s.id, s.start, s.end, s.title, s.notes, l.status, l.nudged "
            "FROM schedule s LEFT JOIN slot_log l ON l.slot_id=s.id AND l.date=? "
            "WHERE s.day=? ORDER BY s.start, s.id",
            (today, now.weekday()),
        ).fetchall()
    items = []
    for r in rows:
        it = dict(r)
        it["nudged"] = bool(it["nudged"])
        start, end = _mins(it["start"]), end_of(it)
        if it["status"]:
            state = it["status"]
        elif m < start:
            state = "upcoming"
        elif m < end:
            state = "now"
        else:
            state = "pending"
        it["state"] = state
        it["end_min"] = end
        it["minutes_until"] = start - m if state == "upcoming" else None
        items.append(it)
    return items


def today_payload(now):
    items = today_view(now)
    return {
        "date": now.strftime("%Y-%m-%d"),
        "weekday": DAYS[now.weekday()],
        "items": items,
        "now": [i for i in items if i["state"] == "now"],
        "next": next((i for i in items if i["state"] == "upcoming"), None),
        "pending": [i for i in items if i["state"] == "pending"],
        "reviews_due": due_reviews(now),
    }


def set_status(slot_id, status, now):
    """status is 'done', 'skipped' or 'clear'. Applies to today's occurrence of the slot."""
    today = now.strftime("%Y-%m-%d")
    value = None if status == "clear" else status
    with db.conn() as c:
        if not c.execute("SELECT 1 FROM schedule WHERE id=?", (slot_id,)).fetchone():
            raise ValueError("Slot not found")
        c.execute(
            "INSERT INTO slot_log(slot_id, date, status) VALUES(?,?,?) "
            "ON CONFLICT(slot_id, date) DO UPDATE SET status=excluded.status",
            (slot_id, today, value),
        )


def reset_today(c, slot_id, now=None):
    """Call after a slot's day or times change: forget today's unanswered check-in for it."""
    today = (now or datetime.now()).strftime("%Y-%m-%d")
    c.execute("DELETE FROM slot_log WHERE slot_id=? AND date=? AND status IS NULL", (slot_id, today))


# ---------------------------------------------------------------- history for the model

def week_log(now):
    """Done/skipped counts per slot title over the last 7 days, as short text lines."""
    since = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    with db.conn() as c:
        rows = c.execute(
            "SELECT s.title, l.status, COUNT(*) AS n FROM slot_log l "
            "JOIN schedule s ON s.id=l.slot_id WHERE l.date>=? AND l.status IS NOT NULL "
            "GROUP BY s.title, l.status ORDER BY s.title",
            (since,),
        ).fetchall()
    per = {}
    for r in rows:
        per.setdefault(r["title"], {})[r["status"]] = r["n"]
    lines = []
    for title, counts in per.items():
        bits = [f"{counts[k]} {k}" for k in ("done", "skipped") if k in counts]
        lines.append(f"- {title}: {', '.join(bits)}")
    return lines[:12]


def prompt_context(now):
    """The 'right now' block that goes into the model's system prompt."""
    items = today_view(now)
    current = [f"{span(i)} {i['title']}" for i in items if i["state"] == "now"]
    nxt = next((i for i in items if i["state"] == "upcoming"), None)
    pending = [f"{span(i)} {i['title']}" for i in items if i["state"] == "pending"]
    done = [i["title"] for i in items if i["state"] == "done"]
    skipped = [i["title"] for i in items if i["state"] == "skipped"]

    lines = [f"RIGHT NOW ({now:%H:%M})"]
    lines.append("- Current: " + ("; ".join(current) if current else "nothing scheduled right now"))
    lines.append(
        "- Next: " + (f"{nxt['start']} {nxt['title']} (in {fmt_min(nxt['minutes_until'])})" if nxt else "nothing more today")
    )
    if pending:
        lines.append("- Time has passed with no update: " + "; ".join(pending))
    progress = []
    if done:
        progress.append("done: " + ", ".join(done))
    if skipped:
        progress.append("skipped: " + ", ".join(skipped))
    lines.append("TODAY'S PROGRESS: " + ("; ".join(progress) if progress else "nothing marked yet"))
    wl = week_log(now)
    if wl:
        lines.append("LAST 7 DAYS (slots the user marked)")
        lines.extend(wl)
    tc = tutor_context(now)
    if tc:
        lines.append(tc)
    return "\n".join(lines)


# ---------------------------------------------------------------- tutor reviews

def due_reviews(now):
    """How many quiz questions are due for spaced review today."""
    with db.conn() as c:
        return c.execute(
            "SELECT COUNT(*) AS n FROM questions WHERE next_due IS NOT NULL AND next_due<=?",
            (now.strftime("%Y-%m-%d"),),
        ).fetchone()["n"]


def tutor_context(now):
    """A short summary of the topics being learned, for the model's system prompt."""
    with db.conn() as c:
        rows = c.execute(
            "SELECT t.name, t.level, COALESCE(SUM(q.n_seen), 0) AS seen, COALESCE(SUM(q.n_right), 0) AS right_, "
            "COALESCE(SUM(q.next_due IS NOT NULL AND q.next_due <= ?), 0) AS due "
            "FROM topics t LEFT JOIN questions q ON q.topic_id = t.id GROUP BY t.id ORDER BY t.name LIMIT 10",
            (now.strftime("%Y-%m-%d"),),
        ).fetchall()
    if not rows:
        return ""
    lines = ["TUTOR (topics the user is learning)"]
    for r in rows:
        acc = f"{round(100 * r['right_'] / r['seen'])}% correct over {r['seen']} answers" if r["seen"] else "no answers yet"
        lines.append(f"- {r['name']} ({r['level']}): {acc}, {r['due']} due for review")
    return "\n".join(lines)


# ---------------------------------------------------------------- nudges

def check_nudges(now):
    """Once per slot per day: ask for an update when its time has passed with no answer."""
    m = now.hour * 60 + now.minute
    today = now.strftime("%Y-%m-%d")
    msgs = []
    with db.conn() as c:
        for it in today_view(now):
            if it["state"] != "pending" or it["nudged"]:
                continue
            late = m - (it["end_min"] + NUDGE_AFTER_MIN)
            if 0 <= late <= NUDGE_MAX_LATE_MIN:
                c.execute(
                    "INSERT INTO slot_log(slot_id, date, status, nudged) VALUES(?,?,NULL,1) "
                    "ON CONFLICT(slot_id, date) DO UPDATE SET nudged=1",
                    (it["id"], today),
                )
                msgs.append(f"No update on {span(it)} {it['title']}. Done or skipped? Mark it in the Today panel.")
    for text in msgs:  # notify after the connection closes to avoid a database lock
        notify(text)
    return msgs


# ---------------------------------------------------------------- briefing

def briefing_minutes():
    raw = os.getenv("NOVA_BRIEFING_TIME", DEFAULT_BRIEFING).strip()
    try:
        h, m = map(int, raw.split(":"))
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError
        return h * 60 + m
    except ValueError:
        return _mins(DEFAULT_BRIEFING)


def build_briefing(now):
    items = today_view(now)
    today = now.strftime("%Y-%m-%d")
    yday = now - timedelta(days=1)
    with db.conn() as c:
        rems = c.execute(
            "SELECT time, title FROM reminders WHERE date=? AND notified=0 ORDER BY time", (today,)
        ).fetchall()
        yrows = c.execute(
            "SELECT l.status FROM schedule s LEFT JOIN slot_log l ON l.slot_id=s.id AND l.date=? WHERE s.day=?",
            (yday.strftime("%Y-%m-%d"), yday.weekday()),
        ).fetchall()

    parts = ["Good morning."]
    if items:
        parts.append("Today: " + ", ".join(f"{i['start']} {i['title']}" for i in items) + ".")
    else:
        parts.append("Nothing scheduled today.")
    if rems:
        parts.append(f"Reminders: " + ", ".join(f"{r['time']} {r['title']}" for r in rems) + ".")
    if yrows:
        done = sum(1 for r in yrows if r["status"] == "done")
        skipped = sum(1 for r in yrows if r["status"] == "skipped")
        unmarked = sum(1 for r in yrows if r["status"] is None)
        bits = [f"{done} done", f"{skipped} skipped"] + ([f"{unmarked} not marked"] if unmarked else [])
        parts.append("Yesterday: " + ", ".join(bits) + ".")
    reviews = due_reviews(now)
    if reviews:
        parts.append(f"{reviews} quiz question{'s' if reviews != 1 else ''} due for review.")
    text = " ".join(parts)
    return text if len(text) <= 240 else text[:237].rstrip() + "..."


def maybe_send_briefing(now):
    """Send today's briefing once, at the set time (or on startup if it was missed)."""
    key = f"briefing:{now:%Y-%m-%d}"
    if now.hour >= BRIEF_LATEST_HOUR or now.hour * 60 + now.minute < briefing_minutes():
        return None
    with db.conn() as c:
        if c.execute("SELECT 1 FROM kv WHERE key=?", (key,)).fetchone():
            return None
        c.execute("DELETE FROM kv WHERE key LIKE 'briefing:%'")  # drop older days
        c.execute("INSERT INTO kv(key, value) VALUES(?, '1')", (key,))
    text = build_briefing(now)
    notify(text)
    return text


def tick(now=None):
    now = now or datetime.now()
    try:
        check_nudges(now)
        maybe_send_briefing(now)
    except Exception as e:  # never let one bad tick stop the scheduler
        print(f"[nova] coach tick failed: {e}")
