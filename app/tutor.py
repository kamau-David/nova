"""Tutor: topics, AI-written explanations and quizzes, answer tracking, and spaced review
(Leitner boxes). The model writes content; grading and scheduling are plain code, so
answering questions is instant and free."""
import json
import random
import re
import sqlite3
from datetime import datetime, timedelta

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import brain, chats, db


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


class AIError(Exception):
    pass


LEVELS = ("beginner", "intermediate", "advanced")
INTERVALS = {1: 1, 2: 3, 3: 7, 4: 14, 5: 30}  # days until a question is due again, by box
LEVEL_HINT = {
    "beginner": "The student is new to this. Assume no background, define terms, use everyday analogies.",
    "intermediate": "The student knows the basics. Skip basic definitions; focus on how things fit together and common pitfalls.",
    "advanced": "The student is experienced. Be concise; cover internals, edge cases and trade-offs.",
}
EXPLAIN_SYS = (
    "You are Nova's tutor. Write in plain text: short paragraphs, no markdown headings, no bold or italic "
    "markers, no tables. Put code in triple-backtick fences. Be accurate, and say so if you are unsure."
)
QUIZ_SYS = (
    "You write multiple-choice practice questions for a student. Reply with ONLY a JSON array. "
    "No markdown fences, no commentary before or after."
)


def _now():
    return datetime.now()


def _day(offset=0):
    return (_now() + timedelta(days=offset)).strftime("%Y-%m-%d")


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


# ---------------------------------------------------------------- model access

def _ask(system, user):
    try:
        text = brain.complete(system, [{"role": "user", "content": user}])
    except Exception as e:
        raise AIError(f"{type(e).__name__}: {e}")
    text = (text or "").strip()
    if not text:
        raise AIError("The AI returned an empty answer. Try again.")
    return text


def _profile():
    try:
        return brain.PROFILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# ---------------------------------------------------------------- topics

def _topic(c, topic_id):
    row = c.execute("SELECT * FROM topics WHERE id=?", (topic_id,)).fetchone()
    if not row:
        raise NotFound("Topic not found")
    return row


def add_topic(name, level="beginner"):
    name = " ".join(name.split())[:80]
    if not name:
        raise ValueError("Topic name cannot be empty")
    if level not in LEVELS:
        raise ValueError("Unknown level")
    with db.conn() as c:
        try:
            cur = c.execute("INSERT INTO topics(name, level) VALUES(?, ?)", (name, level))
        except sqlite3.IntegrityError:
            raise Conflict("That topic already exists")
    return cur.lastrowid


def set_level(topic_id, level):
    if level not in LEVELS:
        raise ValueError("Unknown level")
    with db.conn() as c:
        _topic(c, topic_id)
        c.execute("UPDATE topics SET level=? WHERE id=?", (level, topic_id))


def delete_topic(topic_id):
    with db.conn() as c:
        _topic(c, topic_id)
        c.execute("DELETE FROM attempts WHERE question_id IN (SELECT id FROM questions WHERE topic_id=?)", (topic_id,))
        c.execute("DELETE FROM questions WHERE topic_id=?", (topic_id,))
        c.execute("DELETE FROM topics WHERE id=?", (topic_id,))


def topic_stats(c, topic_id, today):
    r = c.execute(
        "SELECT COUNT(*) AS n, "
        "COALESCE(SUM(n_seen > 0), 0) AS answered, COALESCE(SUM(n_seen), 0) AS seen, "
        "COALESCE(SUM(n_right), 0) AS right_, "
        "COALESCE(SUM(next_due IS NOT NULL AND next_due <= ?), 0) AS due, "
        "COALESCE(SUM(n_wrong > 0 AND box <= 2 AND n_seen > 0), 0) AS weak, "
        "COALESCE(SUM(box >= 4), 0) AS mastered "
        "FROM questions WHERE topic_id=?",
        (today, topic_id),
    ).fetchone()
    return {
        "n": r["n"], "answered": r["answered"], "seen": r["seen"],
        "accuracy": round(100 * r["right_"] / r["seen"]) if r["seen"] else None,
        "due": r["due"], "weak": r["weak"], "mastered": r["mastered"],
    }


def overview():
    today = _day()
    with db.conn() as c:
        rows = c.execute("SELECT id, name, level FROM topics ORDER BY name COLLATE NOCASE").fetchall()
        topics = []
        for r in rows:
            d = dict(r)
            d["stats"] = topic_stats(c, r["id"], today)
            topics.append(d)
        total = c.execute(
            "SELECT COUNT(*) AS n FROM questions WHERE next_due IS NOT NULL AND next_due <= ?", (today,)
        ).fetchone()["n"]
    return {"topics": topics, "total_due": total}


def detail(topic_id):
    with db.conn() as c:
        t = _topic(c, topic_id)
        return {
            "topic": {"id": t["id"], "name": t["name"], "level": t["level"], "notes": t["notes"]},
            "stats": topic_stats(c, topic_id, _day()),
        }


# ---------------------------------------------------------------- explanations

def explain(topic_id, mode="explain"):
    with db.conn() as c:
        t = _topic(c, topic_id)
    name, level, prev = t["name"], t["level"], (t["notes"] or "")[:3000]
    asks = {
        "explain": (
            f'Explain "{name}". Give: the big picture in one short paragraph; the 3-5 key ideas; one worked '
            "example (with code if relevant); 2 common mistakes; and finish with one line on what to practice next."
        ),
        "simpler": (
            f'Explain "{name}" again, much more simply: shorter sentences, one everyday analogy, one tiny example.'
            + (f"\n\nYour previous explanation, which was too hard:\n{prev}" if prev else "")
        ),
        "deeper": (
            f'Go deeper on "{name}": how it works underneath, edge cases, best practices, and one harder example.'
            + (f"\n\nYour previous explanation, which the student has already read:\n{prev}" if prev else "")
        ),
    }
    if mode not in asks:
        raise ValueError("Unknown explanation mode")
    prof = _profile()
    user = f"{LEVEL_HINT[level]}\n" + (f"About the student: {prof}\n" if prof else "") + f"\n{asks[mode]}"
    text = _ask(EXPLAIN_SYS, user)
    with db.conn() as c:
        c.execute("UPDATE topics SET notes=? WHERE id=?", (text, topic_id))
    return text


# ---------------------------------------------------------------- question generation

class Q(BaseModel):
    question: str = Field(min_length=5, max_length=1500)
    options: list[str] = Field(min_length=4, max_length=4)
    answer: int = Field(ge=0, le=3)
    explanation: str = Field(default="", max_length=1500)

    @field_validator("options", mode="before")
    @classmethod
    def clean_options(cls, v):
        if not isinstance(v, list):
            raise ValueError("options must be a list")
        v = [str(x).strip() for x in v]
        if any(not x for x in v) or len({x.lower() for x in v}) != len(v):
            raise ValueError("options must be non-empty and distinct")
        return v


def parse_questions(raw):
    """Pull valid questions out of the model's reply; anything malformed is skipped."""
    s = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("["), s.rfind("]")
    if a < 0 or b <= a:
        return []
    try:
        data = json.loads(s[a : b + 1])
    except ValueError:
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        try:
            out.append(Q.model_validate(item))
        except ValidationError:
            continue
    return out


def shuffled(q, rng=random):
    """Models like to put the right answer first. Shuffle and return (options, new answer index)."""
    order = list(range(4))
    rng.shuffle(order)
    return [q.options[i] for i in order], order.index(q.answer)


def _generate(topic_id, n):
    with db.conn() as c:
        t = _topic(c, topic_id)
        stats = topic_stats(c, topic_id, _day())
        existing = [r["question"] for r in c.execute(
            "SELECT question FROM questions WHERE topic_id=? ORDER BY id DESC", (topic_id,))]
    seen = {_norm(x) for x in existing}
    avoid = "\n".join("- " + x[:100].replace("\n", " ") for x in existing[:30]) or "(none yet)"
    acc = stats["accuracy"]
    acc_txt = f"{acc}%" if acc is not None else "unknown (new topic)"

    got = []
    for _ in range(2):  # one retry if the first reply was short or malformed
        want = n - len(got)
        if want <= 0:
            break
        user = (
            f"Topic: {t['name']}\nStudent level: {t['level']}. Recent accuracy on this topic: {acc_txt} "
            "(make questions harder if above 80%, easier if below 50%).\n\n"
            f"Write {want} multiple-choice questions. Each item is a JSON object:\n"
            '{"question": "...", "options": ["...", "...", "...", "..."], "answer": <index 0-3 of the correct option>, '
            '"explanation": "1-3 sentences: why the answer is right and why the most tempting wrong option is wrong"}\n\n'
            "Rules: exactly 4 distinct options; exactly one correct; test understanding, not trivia; vary the "
            "difficulty and the sub-topics; write code inside a question as plain text using \\n for line breaks; "
            f"do not repeat or closely paraphrase these existing questions:\n{avoid}"
        )
        for q in parse_questions(_ask(QUIZ_SYS, user)):
            key = _norm(q.question)
            if key in seen:
                continue
            seen.add(key)
            got.append(q)
            if len(got) >= n:
                break
    if not got:
        raise AIError("The AI did not return usable questions. Try again.")
    with db.conn() as c:
        for q in got:
            opts, ans = shuffled(q)
            c.execute(
                "INSERT INTO questions(topic_id, question, options, answer, explanation) VALUES(?,?,?,?,?)",
                (topic_id, q.question.strip(), json.dumps(opts), ans, q.explanation.strip()),
            )
    return len(got)


# ---------------------------------------------------------------- quiz and review

def _public(r):
    return {
        "id": r["id"], "topic_id": r["topic_id"], "topic": r["topic"],
        "question": r["question"], "options": json.loads(r["options"]),
    }


_SELECT = "SELECT q.*, t.name AS topic FROM questions q JOIN topics t ON t.id = q.topic_id "


def pick_quiz(topic_id, count):
    """Fresh (never answered) questions first, writing more with the model when the bank runs short."""
    count = max(3, min(20, count))
    today = _day()
    with db.conn() as c:
        _topic(c, topic_id)
        fresh = c.execute(
            _SELECT + "WHERE q.topic_id=? AND q.n_seen=0 ORDER BY q.id LIMIT ?", (topic_id, count)
        ).fetchall()
    if len(fresh) < count:
        try:
            _generate(topic_id, max(count - len(fresh), 5))
        except AIError:
            if not fresh:
                raise
        with db.conn() as c:
            fresh = c.execute(
                _SELECT + "WHERE q.topic_id=? AND q.n_seen=0 ORDER BY q.id LIMIT ?", (topic_id, count)
            ).fetchall()
    picked = list(fresh)
    if len(picked) < count:  # still short: top up with questions that are due for review
        have = {r["id"] for r in picked}
        with db.conn() as c:
            due = c.execute(
                _SELECT + "WHERE q.topic_id=? AND q.next_due IS NOT NULL AND q.next_due<=? "
                "ORDER BY q.box, q.next_due, q.id", (topic_id, today),
            ).fetchall()
        picked += [r for r in due if r["id"] not in have][: count - len(picked)]
    if not picked:
        raise AIError("No questions available. Try again.")
    return [_public(r) for r in picked]


def due_questions(topic_id=None, limit=20):
    limit = max(1, min(50, limit))
    sql = _SELECT + "WHERE q.next_due IS NOT NULL AND q.next_due <= ? "
    args = [_day()]
    if topic_id is not None:
        sql += "AND q.topic_id=? "
        args.append(topic_id)
    sql += "ORDER BY q.box, q.next_due, q.id LIMIT ?"
    args.append(limit)
    with db.conn() as c:
        if topic_id is not None:
            _topic(c, topic_id)
        rows = c.execute(sql, args).fetchall()
    return [_public(r) for r in rows]


def answer(question_id, choice, retry=False):
    """Grade an answer and move the question between Leitner boxes.
    retry=True (re-asking a question missed minutes ago) records the attempt but leaves the schedule alone."""
    with db.conn() as c:
        q = c.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
        if not q:
            raise NotFound("Question not found")
        if not 0 <= choice < len(json.loads(q["options"])):
            raise ValueError("Invalid choice")
        correct = choice == q["answer"]
        c.execute("INSERT INTO attempts(question_id, chosen, correct) VALUES(?,?,?)", (question_id, choice, int(correct)))
        box, due = q["box"], q["next_due"]
        if not retry:
            box = min(5, (q["box"] or 1) + 1) if correct else 1
            due = _day(INTERVALS[box])
            c.execute(
                "UPDATE questions SET box=?, next_due=?, n_seen=n_seen+1, n_right=n_right+?, n_wrong=n_wrong+?, "
                "last_seen=? WHERE id=?",
                (box, due, int(correct), int(not correct), _day(), question_id),
            )
    return {
        "correct": correct, "answer": q["answer"], "explanation": q["explanation"] or "",
        "box": box, "next_due": due,
    }


# ---------------------------------------------------------------- mistakes + chat

def explain_mistakes(topic_id):
    with db.conn() as c:
        t = _topic(c, topic_id)
        rows = c.execute(
            "SELECT q.question, q.options, q.answer, a.chosen FROM attempts a "
            "JOIN questions q ON q.id = a.question_id "
            "WHERE a.id IN (SELECT MAX(a2.id) FROM attempts a2 JOIN questions q2 ON q2.id = a2.question_id "
            "WHERE q2.topic_id=? AND a2.correct=0 GROUP BY a2.question_id) "
            "ORDER BY a.id DESC LIMIT 8",
            (topic_id,),
        ).fetchall()
    if not rows:
        raise ValueError("No mistakes recorded for this topic yet")
    letters = "ABCD"
    blocks = []
    for r in rows:
        opts = json.loads(r["options"])
        blocks.append(
            f"Question: {r['question']}\nOptions: " + " | ".join(f"{letters[i]}) {o}" for i, o in enumerate(opts))
            + f"\nStudent chose {letters[r['chosen']]}; correct was {letters[r['answer']]}."
        )
    user = (
        f"{LEVEL_HINT[t['level']]}\nTopic: {t['name']}\n\nThe student got these questions wrong:\n\n"
        + "\n\n".join(blocks)
        + "\n\nExplain, in plain text, the underlying ideas the student is mixing up (group related mistakes), "
        "give a short fix for each, and finish with a 3-step study plan."
    )
    return _ask(EXPLAIN_SYS, user)


def open_chat(topic_id):
    with db.conn() as c:
        t = _topic(c, topic_id)
    chat_id = chats.create()
    chats.rename(chat_id, f"Tutor: {t['name']}")
    return chat_id
