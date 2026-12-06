from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler

from . import db

WINDOW_MIN = 5  # a reminder is "on time" if it fires within 5 minutes of its start
EXPIRE_MIN = 24 * 60  # a one-off reminder missed by more than a day is dropped silently


def _notify(text):
    with db.conn() as c:
        c.execute("INSERT INTO notifications(text) VALUES(?)", (text,))
    try:
        from plyer import notification

        notification.notify(title="Nova", message=text, timeout=10)
    except Exception as e:  # desktop popup is best-effort; the web UI still shows it
        print(f"[nova] desktop notification failed: {e}")


def check():
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    minutes_now = now.hour * 60 + now.minute
    due = []
    with db.conn() as c:
        # weekly slots
        rows = c.execute(
            "SELECT * FROM schedule WHERE day=? AND (last_notified IS NULL OR last_notified<>?)",
            (now.weekday(), today),
        ).fetchall()
        for r in rows:
            h, m = map(int, r["start"].split(":"))
            late = minutes_now - (h * 60 + m)
            if 0 <= late <= WINDOW_MIN:
                c.execute("UPDATE schedule SET last_notified=? WHERE id=?", (today, r["id"]))
                due.append(f"{r['start']} - {r['title']}" + (f"\n{r['notes']}" if r["notes"] else ""))

        # one-off dated reminders (also catches ones missed while the PC was off)
        rems = c.execute("SELECT * FROM reminders WHERE notified=0 AND date<=?", (today,)).fetchall()
        for r in rems:
            when = datetime.strptime(f"{r['date']} {r['time']}", "%Y-%m-%d %H:%M")
            late = (now - when).total_seconds() / 60
            if late < 0:
                continue  # not due yet
            c.execute("UPDATE reminders SET notified=1 WHERE id=?", (r["id"],))
            if late > EXPIRE_MIN:
                continue
            tag = "Missed reminder" if late > WINDOW_MIN else "Reminder"
            when_txt = r["time"] if r["date"] == today else f"{r['date']} {r['time']}"
            due.append(f"{tag} ({when_txt}): {r['title']}" + (f"\n{r['notes']}" if r["notes"] else ""))
    for text in due:  # notify after the connection is closed to avoid a DB lock
        _notify(text)


scheduler = BackgroundScheduler()
scheduler.add_job(check, "interval", seconds=30, id="reminders")
