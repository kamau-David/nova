import os
import re
from datetime import datetime
from pathlib import Path

from . import db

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


def system_prompt():
    now = datetime.now()
    profile = PROFILE.read_text(encoding="utf-8") if PROFILE.exists() else "(no profile yet)"
    with db.conn() as c:
        today = c.execute(
            "SELECT start, end, title FROM schedule WHERE day=? ORDER BY start", (now.weekday(),)
        ).fetchall()
        mem = c.execute("SELECT text FROM memory ORDER BY id DESC LIMIT 40").fetchall()

    today_txt = "\n".join(
        f"- {r['start']}{'-' + r['end'] if r['end'] else ''} {r['title']}" for r in today
    ) or "- (nothing scheduled)"
    mem_txt = "\n".join(f"- {r['text']}" for r in reversed(mem)) or "- (nothing yet)"

    return f"""You are Nova, a personal assistant, daily-life partner and tutor for one person.
Be direct, warm and concise. Give honest assessments, not flattery.

ABOUT THE USER
{profile}

NOW: {DAYS[now.weekday()]} {now:%Y-%m-%d %H:%M}

TODAY'S SCHEDULE
{today_txt}

WHAT YOU REMEMBER
{mem_txt}

RULES
- Use the schedule to say what the user should be doing now or next when relevant.
- As a tutor: explain simply, then check understanding with a short question or quiz.
- You cannot change the schedule yourself yet. If asked, tell the user to use the schedule panel.
- If the user shares a durable fact, goal, preference or learning progress worth keeping, end your reply
  with one line like [[remember: short fact]]. Do not use it for small talk or temporary things.
"""


def chat(user_text):
    with db.conn() as c:
        rows = c.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT 20").fetchall()
    history = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    history.append({"role": "user", "content": user_text})

    raw = complete(system_prompt(), history)

    facts = [f.strip() for f in REMEMBER.findall(raw) if f.strip()]
    reply = REMEMBER.sub("", raw).strip()

    with db.conn() as c:
        c.execute("INSERT INTO messages(role, content) VALUES('user', ?)", (user_text,))
        c.execute("INSERT INTO messages(role, content) VALUES('assistant', ?)", (reply,))
        for f in facts:
            c.execute("INSERT INTO memory(text) VALUES(?)", (f,))
    return reply
