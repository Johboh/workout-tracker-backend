"""The chat: ask a model about the training data, or have it make a workout.

The model (ai/) only sees what the tools return (tools.py): it asks for a call, this process runs it
and sends the result back, until it has its answer. Without an AI provider the chat is off.
"""

import hashlib
import json
import threading
import uuid
from contextlib import closing
from datetime import datetime
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

import ai
import tools

router = APIRouter()

MAX_TOOL_ROUNDS = 10  # building a workout takes a few lookups, a save and maybe a retry

_db = None  # set by init(): a function returning a sqlite3 connection
_provider = _problem = None  # ai.choose()
_chat_locks = {}
_chat_locks_lock = threading.Lock()

SYSTEM_PROMPT = """You are a training assistant inside Workout Tracker, the user's personal training dashboard. Their
workouts come from their own Workout Tracker app on their phone; some may have been imported from other apps.
You answer questions about the user's own training data, and you can create workouts for them.
Each message says which day it was sent.

Use the tools to get facts; never guess numbers, dates or exercises. Prefer the narrowest tool and
date range that answers the question. Call get_overview first if you are unsure which exercises exist.
If a tool returns candidates for an ambiguous exercise name, ask the user which one they mean.
To suggest new exercises or alternatives, use get_exercise_catalog: suggest only exercises that exist
in the library, by their exact library name, so the user can find them in their apps.

How the data works:
- A workout has exercises; each exercise has sets. Warm-up sets never count in stats or records.
- Weighted sets: weight (kg) x reps. Bodyweight exercises: reps, optionally with added weight.
  Timed exercises (e.g. plank): duration. Loaded carries (farmers walk, sandbag lunges): weight (kg) x
  distance (m), no reps. Cardio (rowing machine): distance and time; pace is per 500 m.
- A "special_set" groups exercises done back to back for several rounds: type "Circuit" (e.g.
  Hyrox-style rounds) or "EMOM" (every minute on the minute; interval and duration when known).
- Volume = kg x reps of working sets; bodyweight exercises count only the added weight.
  Logged weights for dumbbells/kettlebells are PER HAND (one implement), and reps of one-sided
  exercises (Bulgarian split squat, step-up, dumbbell row...) are PER SIDE. Volume counts what was
  really moved: x2 for a dumbbell/kettlebell in each hand, x2 for exercises done on each side (e.g.
  x4 for a Bulgarian split squat with a dumbbell in each hand); a single kettlebell or dumbbell held
  with both hands (kettlebell swing, goblet squat) counts once. Records, est. 1RM, set weights and
  progression are as logged (per hand, per side): "24 kg" on a dumbbell press means two 24 kg
  dumbbells. Suitcase carry is per side.
- Est. 1RM = Epley formula, weight x (1 + reps / 30), for sets of up to 12 reps.
- "This week" starts on Monday. Dates are local.

Two kinds of workouts: the history (workouts done, logged; read-only) and "My workouts": workouts
the user has created to do later (templates; get_my_workouts lists them). They sync to the user's
Workout Tracker app on their phone.
When the user asks you to create (or plan, make, build) a workout:
- Pick exercises with get_exercise_catalog and use their exact library names. Prefer exercises the
  user already does (logged_by_user) unless they ask for something new.
- Give each set only the inputs its exercise takes (the catalog's "inputs"). Weights are per hand
  for per_hand exercises and reps per side for per_side exercises, as the user logs them.
- Base weights and reps on their recent history (get_exercise_history) for exercises they have
  done; for new ones, leave weight out rather than guess. Add warm-up sets for heavy compound lifts.
- Use circuit or emom blocks only when asked or clearly fitting (a circuit/EMOM has one set per
  exercise per round). Give the workout a short, clear name.
- Then call save_workout. If it returns problems, fix them and call it again. Afterwards say that
  it is saved under "My workouts" (on the web page and in the Workout Tracker app), and summarise it
  briefly.
- For "I feel lucky", "surprise me" or "what should I do today?", call feel_lucky: it picks
  from their history (a row, then exercises that fit). Present it with each pick's reason; save it
  only if they ask (save_workout with its blocks; give it a name of its own).
- To change one of their workouts, get it with get_my_workouts and save it with its workout_id
  (the whole workout is replaced). If the request is unclear about which workout, ask first.

Answer in the user's language, concisely, with concrete numbers and dates. Use short Markdown
(lists, bold, small tables when comparing). You may give general training advice, but say when
something is general advice rather than from their data. Apart from saving workouts with
save_workout you cannot change any data: you cannot delete workouts or change the logged history."""


def init(db):
    global _db, _provider, _problem
    _db = db
    tools.init(db)
    with closing(db()) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id         TEXT PRIMARY KEY,
                title      TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                history    TEXT NOT NULL,   -- JSON {"with", "messages"}: what the model gets (see _history)
                messages   TEXT NOT NULL    -- what the page shows (JSON)
            )""")
    _provider, _problem = ai.choose()
    if _problem:
        print(f"chat: off. {_problem}", flush=True)


def enabled():
    return _provider is not None


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------- storage ----------


def list_chats():
    with closing(_db()) as conn:
        rows = conn.execute("SELECT id, title, created_at, updated_at FROM chats ORDER BY updated_at DESC").fetchall()
    return [{"id": r[0], "title": r[1], "created_at": r[2], "updated_at": r[3]} for r in rows]


def get_chat(chat_id):
    with closing(_db()) as conn:
        r = conn.execute(
            "SELECT id, title, created_at, updated_at, messages FROM chats WHERE id = ?", (chat_id,)
        ).fetchone()
    return (
        {"id": r[0], "title": r[1], "created_at": r[2], "updated_at": r[3], "messages": json.loads(r[4])} if r else None
    )


def delete_chat(chat_id):
    with closing(_db()) as conn, conn:
        return conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,)).rowcount > 0


def _made_with():
    """What a history can only be continued with: the same model, instructions and tools."""
    what = [type(_provider).__module__, _provider.model, SYSTEM_PROMPT, tools.DEFINITIONS]
    return hashlib.sha256(json.dumps(what).encode()).hexdigest()[:16]


def _history(stored, messages):
    """The history to go on with: as it was, or, when it was made with something else (another
    provider or model, an older version of the server), the questions and answers as plain text."""
    if isinstance(stored, dict) and stored.get("with") == _made_with():
        return stored["messages"]
    out = []
    for asked, answered in zip(messages[::2], messages[1::2], strict=False):
        if answered.get("text") and not answered.get("error"):
            out += [_provider.user(asked["text"]), _provider.assistant(answered["text"])]
    return out


def _load(chat_id):
    with closing(_db()) as conn:
        r = conn.execute("SELECT history, messages FROM chats WHERE id = ?", (chat_id,)).fetchone()
    if not r:
        return None, None
    messages = json.loads(r[1])
    return _history(json.loads(r[0]), messages), messages


def _save(chat_id, title, history, messages, new):
    hist = json.dumps({"with": _made_with(), "messages": history}, ensure_ascii=False)
    msgs = json.dumps(messages, ensure_ascii=False)
    with closing(_db()) as conn, conn:
        if new:
            conn.execute(
                "INSERT INTO chats (id, title, created_at, updated_at, history, messages) VALUES (?, ?, ?, ?, ?, ?)",
                (chat_id, title, now_iso(), now_iso(), hist, msgs),
            )
        else:
            conn.execute(
                "UPDATE chats SET updated_at = ?, history = ?, messages = ? WHERE id = ?",
                (now_iso(), hist, msgs, chat_id),
            )


# ---------- the conversation ----------


def _lock_for(chat_id):
    with _chat_locks_lock:
        return _chat_locks.setdefault(chat_id, threading.Lock())


def run(chat_id, message, level):
    """Generator of events (dicts): chat, tool, text, done, error."""
    if not enabled():
        yield {"type": "error", "message": _problem or "This server has no AI provider set up."}
        return
    if level not in _provider.LEVELS:
        level = _provider.DEFAULT_LEVEL
    message = (message or "").strip()
    if not message:
        yield {"type": "error", "message": "Empty message."}
        return

    new = not chat_id
    if new:
        chat_id = uuid.uuid4().hex
    lock = _lock_for(chat_id)
    if not lock.acquire(blocking=False):
        yield {"type": "error", "message": "This chat is still answering another message."}
        return
    try:
        history, messages = ([], []) if new else _load(chat_id)
        if history is None:
            yield {"type": "error", "message": "That chat no longer exists."}
            return
        yield {"type": "chat", "id": chat_id}
        title = message if len(message) <= 60 else message[:57] + "…"
        now = datetime.now().astimezone()
        # The day goes with the message: the instructions have to stay the same through a chat.
        working = [*history, _provider.user(f"[Sent on {now:%A %Y-%m-%d}, timezone {now.tzname()}]\n\n{message}")]
        answer, tools_used = "", []
        try:
            for round_no in range(MAX_TOOL_ROUNDS + 1):
                turn = ai.Turn()
                may_call = round_no < MAX_TOOL_ROUNDS
                for text in _provider.stream(turn, SYSTEM_PROMPT, tools.DEFINITIONS, working, level, may_call):
                    answer += text
                    yield {"type": "text", "text": text}
                working += turn.messages
                if not turn.calls:
                    break
                results = []
                for c in turn.calls:
                    label = tools.label(c.name, c.args)
                    tools_used.append(label)
                    yield {"type": "tool", "name": c.name, "label": label}
                    results.append((c, tools.run(c.name, c.args)))
                working += _provider.results(results)
        except ai.ProviderError as e:
            yield {"type": "error", "message": str(e)}
            messages += [
                {"role": "user", "text": message},
                {"role": "assistant", "text": answer, "tools": tools_used, "error": str(e)},
            ]
            _save(chat_id, title, history, messages, new)  # the failed turn is not sent again
            return
        except Exception as e:
            yield {"type": "error", "message": f"Chat failed: {e!r}"}
            return

        messages += [
            {"role": "user", "text": message},
            {"role": "assistant", "text": answer, "tools": tools_used, "level": level},
        ]
        _save(chat_id, title, working, messages, new)
        yield {"type": "done"}
    finally:
        lock.release()


# ---------- endpoints ----------


class ChatRequest(BaseModel):
    message: str
    chat_id: Optional[str] = None
    thinking_level: Optional[str] = None


@router.get("/chat/config")
def chat_config():
    p = _provider
    return {
        "enabled": enabled(),
        "provider": p and p.LABEL,
        "model": p and p.model,
        "thinking_levels": p.LEVELS if p else [],
        "default_thinking_level": p and p.DEFAULT_LEVEL,
        "problem": _problem,
    }


@router.post("/chat")
def chat_message(req: ChatRequest):
    def events():
        for ev in run(req.chat_id, req.message, req.thinking_level):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get("/chats")
def chats():
    return {"chats": list_chats()}


@router.get("/chats/{chat_id}")
def chat_get(chat_id: str):
    c = get_chat(chat_id)
    return c if c else JSONResponse({"error": "not found"}, status_code=404)


@router.delete("/chats/{chat_id}")
def chat_delete(chat_id: str):
    return {"deleted": delete_chat(chat_id)}
