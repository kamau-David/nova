import os
import re
from datetime import datetime
from pathlib import Path

from . import actions, chats, coach, db

PROVIDER = os.getenv("NOVA_PROVIDER", "gemini").lower()  # "gemini" or "openai"
MODEL = os.getenv("NOVA_MODEL", "gemini-2.5-flash" if PROVIDER == "gemini" else "gpt-4o-mini")
PROFILE = Path(__file__).resolve().parent.parent / "profile.md"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
REMEMBER = re.compile(r"\[\[remember:(.*?)\]\]", re.S)

_client = None


def client():
    global _client
    if _client is None:
        if PROVIDER == "gemini":
            from google import genai

            _client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
        else:
            from openai import OpenAI

            _client = OpenAI()  # reads OPENAI_API_KEY
    return _client


def complete(system, history):
    """The only provider-specific code: send the conversation, return the reply text."""
    if PROVIDER == "gemini":
        from google.genai import types

        contents = [
            types.Content(
                role="model" if m["role"] == "assistant" else "user",
                parts=[types.Part(text=m["content"])],
            )
            for m in history
        ]
        resp = client().models.generate_content(
            model=MODEL,
            contents=contents,
            config=types.GenerateContentConfig(system_instruction=system),
        )
        return resp.text or ""
    resp = client().chat.completions.create(
        model=MODEL, messages=[{"role": "system", "content": system}] + history
    )
    return resp.choices[0].message.content or ""


def system_prompt(chat_title=None):
    now = datetime.now()
    profile = PROFILE.read_text(encoding="utf-8") if PROFILE.exists() else "(no profile yet)"
    with db.conn() as c:
        slots = c.execute(
            "SELECT id, day, start, end, title FROM schedule ORDER BY day, start"
        ).fetchall()
        mem = c.execute("SELECT text FROM memory ORDER BY id DESC LIMIT 40").fetchall()
        rems = c.execute(
            "SELECT id, date, time, title FROM reminders WHERE notified=0 OR date>=? "
            "ORDER BY date, time LIMIT 20",
            (now.strftime("%Y-%m-%d"),),
        ).fetchall()

    lines = []
    for r in slots:
        today = " (today)" if r["day"] == now.weekday() else ""
        span = f"{r['start']}-{r['end']}" if r["end"] else r["start"]
        lines.append(f"- [{r['id']}] {DAYS[r['day']]}{today} {span} {r['title']}")
    week_txt = "\n".join(lines) or "- (nothing scheduled)"
    rem_txt = "\n".join(
        f"- [{r['id']}] {r['date']} {r['time']} {r['title']}" for r in rems
    ) or "- (none)"
    mem_txt = "\n".join(f"- {r['text']}" for r in reversed(mem)) or "- (nothing yet)"

    title_line = (
        f"\nCHAT TITLE: {chat_title} (the user keeps separate chats for separate topics)\n"
        if chat_title and chat_title != chats.DEFAULT_TITLE
        else ""
    )

    return f"""You are Nova, a personal assistant, daily-life partner and tutor for one person.
Be direct, warm and concise. Give honest assessments, not flattery.

ABOUT THE USER
{profile}

NOW: {DAYS[now.weekday()]} {now:%Y-%m-%d %H:%M}

{coach.prompt_context(now)}
{title_line}
WEEKLY SCHEDULE (the number in brackets is the slot id)
{week_txt}

ONE-OFF REMINDERS (the number in brackets is the reminder id)
{rem_txt}

WHAT YOU REMEMBER
{mem_txt}

RULES
- Use the schedule to say what the user should be doing now or next when relevant. For "what should I be
  doing now?", answer from RIGHT NOW: the current slot, or the next one and how long until it.
- If something has passed with no update, ask briefly whether it was done or skipped and remind the user to
  mark it in the Today panel. Do not scold. Use LAST 7 DAYS to notice patterns (for example a slot that keeps
  getting skipped) and mention them kindly and directly, once.
- If TUTOR shows reviews due, mention it once and suggest a quick review in the Tutor tab. When the user asks
  to learn something, teach step by step and offer to quiz them. Tracked quizzes live in the Tutor tab.
- As a tutor: explain simply, then check understanding with a short question or quiz.
- To change the schedule, say briefly what you propose, then end with one line per change:
  [[action: {{"op": "add", "day": 0, "start": "09:00", "end": "11:00", "title": "Python practice"}}]]
  [[action: {{"op": "update", "id": 3, "start": "17:00"}}]]
  [[action: {{"op": "delete", "id": 3}}]]
  day is 0=Monday to 6=Sunday, times are 24h HH:MM, id comes from the schedule above. For update, include
  only the fields that change. The user must approve every change, so never say it is already done.
- For a one-off reminder on a specific date (not repeating weekly), use:
  [[action: {{"op": "add_reminder", "date": "2026-12-12", "time": "14:00", "title": "Call the bank"}}]]
  [[action: {{"op": "update_reminder", "id": 2, "time": "15:00"}}]]
  [[action: {{"op": "delete_reminder", "id": 2}}]]
  date is YYYY-MM-DD. Work out words like "tomorrow" or "next Friday" from NOW above. Reminder ids are
  separate from slot ids. Use weekly slots for things that repeat every week.
- If the user shares a durable fact, goal, preference or learning progress worth keeping, end your reply
  with one line like [[remember: short fact]]. Do not use it for small talk or temporary things.
"""


def chat(user_text, chat_id):
    with db.conn() as c:
        chat_row = c.execute("SELECT title FROM chats WHERE id=?", (chat_id,)).fetchone()
        if not chat_row:
            raise LookupError("Chat not found")
        rows = c.execute(
            "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 20", (chat_id,)
        ).fetchall()
    history = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    history.append({"role": "user", "content": user_text})

    raw = complete(system_prompt(chat_row["title"]), history)

    facts = [f.strip() for f in REMEMBER.findall(raw) if f.strip()]
    text, found = actions.extract(REMEMBER.sub("", raw))
    reply = text.strip()

    proposals = []
    for a in found:
        lab = actions.label(a)
        if lab:
            proposals.append({"action": a.model_dump(exclude_none=True), "label": lab})
    if not reply and proposals:
        reply = "Here is the change I propose. Approve it below."

    with db.conn() as c:
        c.execute("INSERT INTO messages(chat_id, role, content) VALUES(?, 'user', ?)", (chat_id, user_text))
        c.execute("INSERT INTO messages(chat_id, role, content) VALUES(?, 'assistant', ?)", (chat_id, reply))
        chats.touch(c, chat_id, user_text)
        for f in facts:
            c.execute("INSERT INTO memory(text) VALUES(?)", (f,))
    return {"reply": reply, "actions": proposals}
