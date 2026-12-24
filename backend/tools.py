"""What the chat and the MCP server can look up and do: plain functions on the local database.

A model never sees the database, only what these return. They only read, except save_workout, which
creates or replaces one of the user's own workouts (a template); the logged history is never changed.

Their signatures and docstrings are what a model is told about them (DEFINITIONS), so write both for
that reader.
"""

import difflib
import inspect
import json
import uuid
from collections import Counter
from contextlib import closing
from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

import analytics
import appsync
import body
import exercise_library
import lucky

MAX_WORKOUTS = 60  # per get_workouts call
MAX_SESSIONS = 80  # per get_exercise_history call

_db = None  # set by init(): a function returning a sqlite3 connection


def init(db):
    global _db
    _db = db


def _parse(d, name):
    if d in (None, ""):
        return None
    try:
        return date.fromisoformat(d)
    except ValueError:
        raise ValueError(f"{name} must be YYYY-MM-DD, got {d!r}")


def _workouts():
    with closing(_db()) as conn:
        return analytics.load_workouts(conn)


def _catalog():
    with closing(_db()) as conn:
        return analytics.load_catalog(conn)


def _other_names():
    with closing(_db()) as conn:
        return exercise_library.other_names(conn)


def get_overview() -> dict:
    """Overview of all training data: the date span, totals, every exercise (with its type,
    muscles worked, number of sessions and when it was last done), the workout names, and the
    current consistency (weekly target, streak). Call this first when unsure what exists."""
    ws = _workouts()
    if not ws:
        return {"workouts": 0, "note": "The database is empty."}
    ex, cat = {}, _catalog()
    for w in ws:
        for x in w["exercises"]:
            e = ex.setdefault(
                x["name"],
                {
                    "exercise": x["name"],
                    "type": x["kind"],
                    "muscles": analytics.muscles_of(x["name"], cat),
                    "sessions": 0,
                },
            )
            e["sessions"] += 1
            e["last_done"] = w["date"].isoformat()
    today = date.today()
    return {
        "first_workout": ws[0]["date"].isoformat(),
        "last_workout": ws[-1]["date"].isoformat(),
        "workouts": len(ws),
        "working_sets": sum(w["sets"] for w in ws),
        "workout_names": dict(Counter(w["name"] for w in ws).most_common()),
        "exercises": sorted(ex.values(), key=lambda e: -e["sessions"]),
        "consistency": analytics.consistency(ws, ws, ws[0]["date"], today, today),
    }


def get_workouts(start_date: str, end_date: str) -> dict:
    """Workouts that started between start_date and end_date (YYYY-MM-DD, inclusive), newest
    first, with every exercise and its sets (weight x reps, warm-ups marked, set notes)."""
    start, end = _parse(start_date, "start_date"), _parse(end_date, "end_date")
    ws = analytics.in_range(_workouts(), start, end)[::-1]
    out = []
    for w in ws[:MAX_WORKOUTS]:
        t = analytics.local(w["start"])
        out.append(
            {
                "date": w["date"].isoformat(),
                "weekday": analytics.WEEKDAYS[w["date"].weekday()],
                "start_time": t.strftime("%H:%M"),
                "minutes": round(w["minutes"]),
                "workout": w["name"],
                "working_sets": w["sets"],
                "volume_kg": round(w["volume"]),
                **({"comment": w["comment"]} if w["comment"] else {}),
                "exercises": [
                    {"exercise": b[1]["name"], "sets": analytics.sets_text(b[1])}
                    if b[0] == "exercise"
                    else {"special_set": analytics.special_set(b[1])}
                    for b in analytics.blocks(w)
                ],
            }
        )
    res = {"workouts": out, "count": len(ws)}
    if len(ws) > MAX_WORKOUTS:
        res["note"] = f"Only the newest {MAX_WORKOUTS} of {len(ws)} are listed; ask for a shorter range."
    return res


def get_exercise_history(exercise: str, start_date: Optional[str] = None, end_date: Optional[str] = None) -> dict:
    """History of one exercise: per session the date, the workout, the best values (heaviest set,
    est. 1RM, most reps, longest time or best pace, depending on the exercise) and all its sets.
    The name is matched loosely ("RDL", "deadlift"); dates are optional (YYYY-MM-DD)."""
    ws = _workouts()
    sessions, kinds = analytics.sessions_by_exercise(ws)
    name, candidates = analytics.match_exercise(exercise, list(sessions), _other_names())
    if not name:
        return {"error": f"No single exercise matches {exercise!r}.", "candidates": candidates}
    start, end = _parse(start_date, "start_date"), _parse(end_date, "end_date")
    lst = [s for s in sessions[name] if (not start or s["date"] >= start) and (not end or s["date"] <= end)]
    keys = {
        "weighted": ["topWeight", "topReps", "e1rm"],
        "bodyweight": ["maxReps", "maxRepsExtra", "maxExtra"],
        "timed": ["maxSec"],
        "carry": ["topWeight", "topWeightM", "maxM", "maxMWeight"],
        "cardio": ["maxKm", "pace"],
    }[kinds[name]]
    if kinds[name] == "cardio":  # best time per distance: t5000 = 5 km
        keys = keys + sorted(analytics.distance_keys(sessions[name]), key=lambda k: int(k[1:]))
    rows = []
    for s in lst[-MAX_SESSIONS:]:
        best = {
            k: (analytics.clock(s[k]) if k in ("maxSec", "pace") or k.startswith("t") else s[k])
            for k in keys
            if s.get(k) is not None
        }
        rows.append(
            {"date": s["date"].isoformat(), "workout": s["workout"], "best": best, "sets": analytics.sets_text(s["x"])}
        )
    res = {
        "exercise": name,
        "type": kinds[name],
        "muscles": analytics.muscles_of(name, _catalog()),
        "sessions": rows,
        "count": len(lst),
        "legend": "topWeight kg x topReps = heaviest set; e1rm = Epley est. 1RM (kg); maxReps; "
        "maxExtra = added kg; maxSec/pace = m:ss (pace per 500 m, best piece of the session); "
        "t<metres> = best time for that distance (t5000 = 5 km), compare times only at equal distance; topWeight kg x topWeightM m = heaviest "
        "carry; maxM m @ maxMWeight kg = longest carry",
    }
    if len(lst) > MAX_SESSIONS:
        res["note"] = f"Only the newest {MAX_SESSIONS} of {len(lst)} sessions are listed."
    return res


def get_personal_records(exercise: Optional[str] = None) -> dict:
    """All-time personal records (heaviest set, most reps, longest, fastest pace...) with the date
    each was set and every earlier time it was beaten. Optionally one exercise. A higher est. 1RM
    alone (more reps at the same weight) is not a record."""
    ws = _workouts()
    recs = analytics.records(ws)
    if exercise:
        name, candidates = analytics.match_exercise(exercise, sorted({r["exercise"] for r in recs}), _other_names())
        if not name:
            return {"error": f"No single exercise matches {exercise!r}.", "candidates": candidates}
        recs = [r for r in recs if r["exercise"] == name]
    else:  # keep the overview short
        recs = [dict(r, times_beaten=len(r["times_beaten"])) for r in recs]
    return {
        "records": recs,
        "note": "Warm-up and failed sets never count. A first session is a baseline, not a record.",
    }


def get_stats(start_date: str, end_date: str) -> dict:
    """Statistics for workouts between start_date and end_date (YYYY-MM-DD, inclusive):
    consistency (weekly target, streaks, breaks), biggest gains per exercise, cardio (rowing)
    totals and pace, when training happens (weekday, hour, duration), fun facts (totals,
    heaviest lift) and the muscle split (working sets per muscle; a set counts for every
    muscle the app lists for its exercise)."""
    start, end = _parse(start_date, "start_date"), _parse(end_date, "end_date")
    with closing(_db()) as conn:
        return analytics.stats(conn, start, end)


def get_exercise_catalog(
    muscle: Optional[str] = None, search: Optional[str] = None, type: Optional[str] = None, only_untried: bool = False
) -> dict:
    """The exercise library, to suggest exercises or
    alternatives and to build workouts. Each has its type (strength, cardio or mobility), the
    muscles it works, and whether the user has ever logged it; when filtered, also its
    equipment, per_side (done one side at a time, reps logged per side), per_hand (one dumbbell or
    kettlebell in each hand, weight logged per hand), user_note (the user's own note, if any) and
    inputs (the set values it takes in a workout: weight, extraWeight, reps, distanceKM, distanceM,
    time). Filters: muscle (one of Abs,
    Back, Biceps, Calves, Chest, Forearms, Glutes, Hamstrings, Hip flexor, Neck, Quads,
    Shoulders, Triceps), search (part of the name), type (strength, cardio or
    mobility), only_untried (never logged). With no filter, only the names are returned, grouped
    by muscle."""
    lib = _library()
    if not lib:
        return {"error": "The exercise library is empty."}
    done = {x["name"].lower() for w in _workouts() for x in w["exercises"]}
    rows = sorted(lib.values(), key=lambda e: e["name"].lower())
    if type:
        rows = [e for e in rows if e["type"] == type.lower()]
    if muscle:
        m = muscle.lower()
        rows = [e for e in rows if m in (x.lower() for x in e["muscles"] + e["categories"])]
    if search:
        q = search.lower()
        rows = [e for e in rows if any(q in n.lower() for n in (e["name"], *e["aliases"]))]
    if only_untried:
        rows = [e for e in rows if e["name"].lower() not in done]
    if not (muscle or search or type or only_untried):
        groups = {}
        for e in rows:
            for c in e["categories"]:
                groups.setdefault(c, []).append(e["name"])
        return {"count": len(rows), "by_category": groups}
    return {
        "count": len(rows),
        "exercises": [
            {
                "name": e["name"],
                **({"also_called": e["aliases"]} if e["aliases"] else {}),
                "type": e["type"],
                "muscles": e["muscles"],
                "equipment": e["equipment"],
                **dict(zip(("per_side", "per_hand"), analytics.flags(e["name"]))),
                "inputs": _inputs(e),
                **({"user_note": e["note"]} if e.get("note") else {}),
                "logged_by_user": e["name"].lower() in done,
            }
            for e in rows[:200]
        ],
        **({"note": f"Only the first 200 of {len(rows)} are listed; narrow the filter."} if len(rows) > 200 else {}),
    }


def _library():
    """{name: exercise} of the exercise library, with all its details."""
    with closing(_db()) as conn:
        return body._library(conn)


PLANNED = ["weight", "extraWeight", "reps", "distanceKM", "distanceM", "time"]


def _inputs(e):
    """The set values an exercise takes in a workout (as the page's editor shows them)."""
    return [k for k in PLANNED if k in e["fields"]] or ["reps"]


def get_my_workouts() -> dict:
    """The workouts the user has created (their templates: plans to do in the app, not the
    history of workouts done), with every block, exercise and planned set, and each one's id
    (needed to change one with save_workout). Doing one updates it to the values done (carry-over)
    unless it is fixed; last_done is when that last happened."""
    with closing(_db()) as conn:
        rows = conn.execute(
            f"SELECT {appsync.TEMPLATE_COLS} FROM templates WHERE deleted = 0 ORDER BY name COLLATE NOCASE"
        ).fetchall()
    out = []
    for r in rows:
        t = appsync._template_out(r)
        out.append(
            {
                "workout_id": t["id"],
                "name": t["name"],
                **({"note": t["note"]} if t.get("note") else {}),
                "updated": t["updated_at"][:10],
                "last_done": (t["last_done"] or "")[:10] or None,
                "fixed": t["fixed"],
                "blocks": t["blocks"],
            }
        )
    return {"count": len(out), "workouts": out}


class PlanSet(BaseModel):
    """One planned set. Give only the inputs the exercise takes (see get_exercise_catalog)."""

    weight: Optional[float] = Field(default=None, description="kg; per hand for dumbbells/kettlebells")
    extraWeight: Optional[float] = Field(default=None, description="kg added to a bodyweight exercise")
    reps: Optional[int] = Field(default=None, description="reps; per side for one-sided exercises")
    distanceKM: Optional[float] = Field(default=None, description="cardio distance in km")
    distanceM: Optional[float] = Field(default=None, description="metres (carries, or short cardio)")
    time: Optional[str] = Field(default=None, description='duration "HH:MM:SS", e.g. "00:00:45"')
    warmup: bool = Field(default=False, description="a warm-up set (not counted in stats)")
    max: bool = Field(default=False, description="as many reps as possible")
    fail: bool = Field(default=False, description="take the set to failure")
    comment: Optional[str] = Field(default=None, description="short cue for this set")


class PlanExercise(BaseModel):
    exercise: str = Field(description="the exact name from the exercise library")
    sets: list[PlanSet] = Field(description="the sets in order; in a circuit or EMOM exactly one per round")
    note: Optional[str] = Field(default=None, description="optional cue for the exercise")


class PlanBlock(BaseModel):
    type: Literal["exercise", "circuit", "emom"] = Field(
        description="exercise: one exercise with its sets; circuit: exercises done back to back for "
        "`rounds` rounds; emom: a set of each exercise starts every interval_seconds"
    )
    exercises: list[PlanExercise] = Field(description="exactly one for type exercise")
    rounds: Optional[int] = Field(default=None, description="circuit and emom only")
    interval_seconds: Optional[int] = Field(default=None, description="emom only, e.g. 60")


def save_workout(
    name: str,
    blocks: list[PlanBlock],
    note: Optional[str] = None,
    workout_id: Optional[str] = None,
    fixed: Optional[bool] = None,
) -> dict:
    """Creates one of the user's own workouts (a template they can start in the app; it shows on
    the page under "My workouts"), or with workout_id (from get_my_workouts) replaces that one
    entirely. Use only exercises from the library by exact name, and per set only the inputs that
    exercise takes. Blocks run in order. fixed: true keeps its values as planned when it is done
    (normally doing it updates it to what was done); left out, a replaced workout keeps its
    setting. Returns the saved workout, or an error to fix and retry."""
    lib = _library()
    if not lib:
        return {"error": "The exercise library is empty."}
    try:
        blocks = [PlanBlock.model_validate(b) if isinstance(b, dict) else b for b in blocks]
    except ValidationError as e:
        return {"error": f"Invalid blocks: {e.errors(include_url=False)}"}
    problems = []
    for bi, b in enumerate(blocks, 1):
        for x in b.exercises:
            e = lib.get(x.exercise)
            if not e:
                close = difflib.get_close_matches(x.exercise, list(lib), n=5, cutoff=0.5)
                q = x.exercise.lower()
                close += [n for n in lib if q in n.lower() and n not in close][:5]
                problems.append(
                    f"block {bi}: {x.exercise!r} is not in the library"
                    + (f"; did you mean one of {close}?" if close else "; search with get_exercise_catalog.")
                )
                continue
            allowed = set(_inputs(e))
            for si, st in enumerate(x.sets, 1):
                used = {k for k in PLANNED if getattr(st, k) is not None}
                if used - allowed:
                    problems.append(
                        f"block {bi}, {x.exercise} set {si}: it takes {sorted(allowed)}, not {sorted(used - allowed)}"
                    )
    if problems:
        return {"error": "Not saved. Fix these and call save_workout again.", "problems": problems}
    data = {"name": name, "blocks": [b.model_dump(exclude_none=True) for b in blocks]}
    if note:
        data["note"] = note
    for b in data["blocks"]:
        for x in b["exercises"]:
            x["sets"] = [{k: v for k, v in st.items() if v is not False} for st in x["sets"]]
    try:
        t = appsync.Template.model_validate(data)
    except ValidationError as e:
        return {
            "error": "Not saved.",
            "problems": [f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors(include_url=False)],
        }
    if workout_id:
        with closing(_db()) as conn:
            cur = conn.execute("SELECT data FROM templates WHERE id = ? AND deleted = 0", (workout_id,)).fetchone()
            if not cur:
                return {
                    "error": f"No workout with id {workout_id!r}; call get_my_workouts, or leave "
                    "workout_id out to create a new one."
                }
        if fixed is None:
            fixed = bool(json.loads(cur[0]).get("fixed"))
    if fixed:
        t = t.model_copy(update={"fixed": True})
    tid = workout_id or str(uuid.uuid4())
    saved = appsync.template_put(tid, t)
    if not isinstance(saved, dict):
        return {"error": "Not saved: the server refused it."}
    return {
        "saved": True,
        "replaced": bool(workout_id),
        "workout_id": saved["id"],
        "name": saved["name"],
        "fixed": saved["fixed"],
        "blocks": saved["blocks"],
        **({"note": saved["note"]} if saved.get("note") else {}),
    }


def feel_lucky(
    familiarity: int = 70, count: int = 4, exclude: Optional[list[str]] = None, seed: Optional[int] = None
) -> dict:
    """Generate an "I feel lucky" workout from the last 30 workouts: a row on the rowing
    machine (2 km or more), then `count` strength exercises for the muscles that need it most
    (waited longest or had little work), spread over different muscles, with last time's sets or
    slightly more (each pick's "plan" says how), and guessed weights for new exercises. familiarity 0-100: the share of the user's regular exercises (100: only
    regulars; 70: mostly; 0: all new or not done lately). exclude: exercise names to leave out.
    seed: any number for a different (near-best) variation; leave it out for the best one.
    Nothing is saved: to keep it, pass its blocks to save_workout."""
    try:
        req = lucky.LuckyRequest(familiarity=familiarity, count=count, exclude=exclude or [], seed=seed)
    except ValueError as e:
        return {"error": str(e)}
    with closing(_db()) as conn:
        res = lucky.generate(conn, req)
    return {k: res[k] for k in ("name", "note", "blocks", "rowing", "picks") if k in res} | (
        {"short": res["short"]} if "short" in res else {}
    )


TOOLS = {
    f.__name__: f
    for f in (
        get_overview,
        get_workouts,
        get_exercise_history,
        get_personal_records,
        get_stats,
        get_exercise_catalog,
        get_my_workouts,
        save_workout,
        feel_lucky,
    )
}


# ---------- for the models ----------


def _arguments(fn):
    """The function's arguments as a pydantic model: to describe them, and to check what a model sent."""
    return create_model(
        fn.__name__,
        __config__=ConfigDict(extra="forbid"),
        **{
            p.name: (p.annotation, ... if p.default is p.empty else p.default)
            for p in inspect.signature(fn).parameters.values()
        },
    )


def _schema(model):
    """Its JSON schema without the titles, which only repeat the names."""

    def walk(x, names=False):
        if isinstance(x, list):
            return [walk(v) for v in x]
        if not isinstance(x, dict):
            return x
        return {k: walk(v, k in ("properties", "$defs")) for k, v in x.items() if names or k != "title"}

    return {"properties": {}, **walk(model.model_json_schema())}


ARGUMENTS = {name: _arguments(fn) for name, fn in TOOLS.items()}
DEFINITIONS = [
    {"name": name, "description": inspect.getdoc(fn), "parameters": _schema(ARGUMENTS[name])}
    for name, fn in TOOLS.items()
]


def label(name, args):
    """What the page shows while a tool runs."""
    a = args or {}
    rng = f" {a.get('start_date', '…')} – {a.get('end_date', '…')}" if a.get("start_date") or a.get("end_date") else ""
    return {
        "get_overview": "Looked at the overview",
        "get_workouts": f"Looked up workouts{rng}",
        "get_exercise_history": f"Looked up {a.get('exercise', 'exercise')} history{rng}",
        "get_personal_records": f"Looked up records{' for ' + a['exercise'] if a.get('exercise') else ''}",
        "get_stats": f"Looked up statistics{rng}",
        "get_my_workouts": "Looked at your workouts",
        "feel_lucky": "Made an “I feel lucky” workout",
        "save_workout": f"{'Updated' if a.get('workout_id') else 'Created'} the workout “{a.get('name', '…')}”",
        "get_exercise_catalog": "Looked in the exercise library"
        + (
            f" ({a.get('muscle') or a.get('search') or a.get('type')})"
            if a.get("muscle") or a.get("search") or a.get("type")
            else ""
        ),
    }.get(name, f"Called {name}")


def run(name, args):
    """The result of a call by a model: whatever goes wrong is told to it as {"error": ...}."""
    fn = TOOLS.get(name)
    if not fn:
        return {"error": f"unknown tool {name}"}
    try:
        checked = ARGUMENTS[name].model_validate(args or {})
        return fn(**{k: getattr(checked, k) for k in checked.model_fields_set})
    except ValidationError as e:
        return {
            "error": f"Invalid arguments: {e.errors(include_url=False, include_input=False, include_context=False)}"
        }
    except Exception as e:
        return {"error": str(e)}
