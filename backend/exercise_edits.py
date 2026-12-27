"""Your own edits to the exercise library: texts, equipment, muscles, how sets are logged and
counted (per side, per hand), the usual bar for a plate calculator, a personal note.

Edits are kept apart from the original (table exercise_edits, by exercise id), and applied on top
of it (exercise_library.fill), so a field can be reset to its original value. The name cannot be
edited: it is the key of the history and the templates.

Exercises can also be created, as a variant of another (POST /exercises/{key}/variant) or by an
import (transfer.py), which knows only the name and what was logged: table own_exercises, with an
id "custom-...".
"""

import json
import re
import uuid
from contextlib import closing
from typing import Any, Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import analytics
import appsync
import body
import exercise_library
import youtube

router = APIRouter()
_db = None
_fetch = None  # main's "one exercise as /exercises/{key} returns it"

TYPES = ["strength", "cardio", "mobility"]
EQUIPMENT = ["barbell", "dumbbell", "kettlebell", "cable", "machine", "bodyweight", "band", "other", None]
LOG_FIELDS = [
    "weight",
    "reps",
    "extraWeight",
    "bodyweight",
    "time",
    "distanceKM",
    "distanceM",
    "calories",
    "time-per-500",
    "rpm",
    appsync.HEART_RATE,
]
TEXT_MAX = {"comment": 10000, "note": 5000}
STEPS_MAX, STEP_MAX = 30, 1000
EDITABLE = [
    "type",
    "equipment",
    "primary_muscles",
    "secondary_muscles",
    "fields",
    "per_side",
    "per_hand",
    "bar_kg",
    "setup",
    "steps",
    "comment",
    "note",
    "youtube",
]


def init(db, fetch_one):
    global _db, _fetch
    _db, _fetch = db, fetch_one


# ---------- reading ----------


def decorate(rows, conn):
    """For /exercises: the names an exercise had before ("former_names", for the app's own data),
    and per edited exercise "edited": {field: the original value it replaces}."""
    edits = {
        i: (json.loads(f), json.loads(o))
        for i, f, o in conn.execute(
            "SELECT x.id, x.fields, l.original FROM exercise_edits x JOIN exercise_library l ON l.id = x.id"
        )
    }
    former = exercise_library.former(conn)
    for e in rows:
        e["custom"] = bool(e.get("custom"))
        e["former_names"] = former.get(e["id"], [])
        if e["id"] in edits:
            ed, orig = edits[e["id"]]
            orig = exercise_library.original(orig, ed)
            e["edited"] = {k: (orig.get(k) or {}).get("en") if k == "comment" else orig.get(k) for k in ed}
    return rows


# ---------- endpoints ----------


class ExerciseEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    set: dict[str, Any] = {}  # field -> new value
    reset: list[str] = Field(default_factory=list)  # fields back to the original (or default) value


def _check(field, v):
    """The validated value, or raises ValueError."""
    if field not in EDITABLE:
        raise ValueError(f"{field} cannot be edited (editable: {', '.join(EDITABLE)})")
    if field == "type":
        if v not in TYPES:
            raise ValueError(f"type must be one of {TYPES}")
    elif field == "equipment":
        if v not in EQUIPMENT:
            raise ValueError(f"equipment must be one of {EQUIPMENT}")
    elif field in ("primary_muscles", "secondary_muscles"):
        if not isinstance(v, list) or any(not isinstance(m, str) or m not in body.REGIONS for m in v):
            raise ValueError(f"{field} must be a list of muscles from /exercises/options")
        v = list(dict.fromkeys(v))
    elif field == "fields":
        if not isinstance(v, list) or not v or any(f not in LOG_FIELDS for f in v):
            raise ValueError(f"fields must be a non-empty list of {LOG_FIELDS}")
        v = list(dict.fromkeys(v))
    elif field in ("per_side", "per_hand"):
        if not isinstance(v, bool):
            raise ValueError(f"{field} must be true or false")
    elif field == "setup":
        if not isinstance(v, list) or any(k not in analytics.SETUP for k in v):
            raise ValueError(f"setup must be a list of {list(analytics.SETUP)}")
        v = list(dict.fromkeys(v))
    elif field == "steps":
        if not isinstance(v, list) or any(not isinstance(s, str) for s in v):
            raise ValueError("steps must be a list of texts")
        v = [s for s in (" ".join(s.split()) for s in v) if s]
        if len(v) > STEPS_MAX or any(len(s) > STEP_MAX for s in v):
            raise ValueError(f"at most {STEPS_MAX} steps of {STEP_MAX} characters")
    elif field == "youtube":
        v = youtube.check(v)
    elif field == "bar_kg":
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100):
            raise ValueError("bar_kg must be a number from 0 to 100, or null")
    elif field in TEXT_MAX:
        if v is not None and not isinstance(v, str):
            raise ValueError(f"{field} must be text or null")
        if v is not None and len(v) > TEXT_MAX[field]:
            raise ValueError(f"{field} is too long (at most {TEXT_MAX[field]} characters)")
        v = v.strip() if v else (None if field == "note" else "")
    return v


@router.get("/exercises/options")
def exercise_options():
    """What the exercise fields can be set to (for an edit form)."""
    return {
        "types": TYPES,
        "equipment": EQUIPMENT,
        "muscles": sorted(body.REGIONS),
        "fields": LOG_FIELDS,
        "setup": analytics.SETUP,
        "editable": EDITABLE,
    }


@router.patch("/exercises/{key:path}")
def exercise_edit(key: str, req: ExerciseEdit):
    """Edit an exercise (by id or exact name): {"set": {field: value}, "reset": [field]}."""
    with closing(_db()) as conn, conn:
        found = exercise_library.find(conn, key)
        if not found:
            return JSONResponse({"error": "no such exercise"}, status_code=404)
        eid, name = found
        orig = json.loads(conn.execute("SELECT original FROM exercise_library WHERE id = ?", (eid,)).fetchone()[0])
        cur = conn.execute("SELECT fields FROM exercise_edits WHERE id = ?", (eid,)).fetchone()
        edits = json.loads(cur[0]) if cur else {}
        try:
            for f in req.reset:
                if f not in EDITABLE:
                    raise ValueError(f"{f} cannot be edited")
                edits.pop(f, None)
            for f, v in req.set.items():
                edits[f] = _check(f, v)
            prim = edits.get("primary_muscles", orig["primary_muscles"])
            sec = edits.get("secondary_muscles", orig["secondary_muscles"])
            both = set(prim) & set(sec)
            if both:
                raise ValueError(f"a muscle cannot be both primary and secondary: {', '.join(sorted(both))}")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=422)
        # a value equal to the original one is not an edit
        if edits.get("equipment", 0) == orig.get("equipment"):
            del edits["equipment"]
        orig = exercise_library.original(orig, edits)
        for f in list(edits):
            if edits[f] == ((orig.get(f) or {}).get("en") or "" if f == "comment" else orig.get(f)):
                del edits[f]
        if edits:
            conn.execute(
                "INSERT INTO exercise_edits (id, name, fields, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET name = excluded.name, fields = excluded.fields, "
                "updated_at = excluded.updated_at",
                (eid, name, json.dumps(edits, ensure_ascii=False), exercise_library.now_iso()),
            )
        else:
            conn.execute("DELETE FROM exercise_edits WHERE id = ?", (eid,))
        exercise_library.fill(conn)
    return _fetch(eid)


# ---------- moving history to another exercise ----------


class MoveHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str  # the exercise (exact library name) the history belongs to
    dry_run: bool = False  # only count what would change


@router.post("/exercises/{key:path}/move-history")
def exercise_move_history(key: str, req: MoveHistory):
    """Moves everything logged as this exercise to another one: {"to": name, "dry_run": false}."""
    with closing(_db()) as conn, conn:
        old, new = exercise_library.find(conn, key), exercise_library.find(conn, req.to)
        old = old[1] if old else key  # history may use a name the library does not have
        if not new:
            return JSONResponse({"error": f"no such exercise: {req.to}"}, status_code=404)
        new = new[1]
        if old == new:
            return JSONResponse({"error": "that is the same exercise"}, status_code=422)
        return {"from": old, "to": new, **exercise_library.rename(conn, {old: new}, req.dry_run)}


# ---------- exercises of your own ----------

CUSTOM = "custom-"
OWN_ID = re.compile(r"custom-[0-9a-f]{12}\Z")
NAME_MAX = 120
CARDIO_FIELDS = {"distanceKM", "calories", "time-per-500", "rpm", appsync.HEART_RATE}


def create(conn, name, fields):
    """An exercise of the user's own from nothing but its name and what its sets have (an import):
    the muscles and the rest are for the user to fill in. Returns its id; fill() after."""
    fields = fields or ["weight", "reps"]
    per_side, per_hand = analytics.default_flags(name)
    d = {
        "id": CUSTOM + uuid.uuid4().hex[:12],
        "name": name,
        "type": "cardio" if CARDIO_FIELDS & set(fields) else "strength",
        "primary_muscles": [],
        "secondary_muscles": [],
        "equipment": None,
        "fields": fields,
        "similar": [],
        "steps": [],
        "comment": {"en": ""},
        "per_side": per_side,
        "per_hand": per_hand,
        "setup": analytics.default_setup(name),
    }
    exercise_library.insert_own(conn, d)
    return d["id"]


class Own(BaseModel):
    """An exercise made in the app without a server. The app may send more than is known here."""

    name: str
    type: str = "strength"
    equipment: Optional[str] = None
    primary_muscles: list[str] = []
    secondary_muscles: list[str] = []
    fields: list[str]
    per_side: bool = False
    per_hand: bool = False
    setup: list[str] = []


@router.put("/exercises/{eid}")
def exercise_put(eid: str, req: Own):
    """Takes over an exercise of the user's own that was made in the app; safe to retry. 409: there is one with that name."""
    if not OWN_ID.match(eid):
        return JSONResponse({"error": "the id must be custom- and 12 hexadecimal digits"}, status_code=400)
    name = " ".join(req.name.split())
    if not name or len(name) > NAME_MAX:
        return JSONResponse({"error": "the name must be 1-120 characters"}, status_code=422)
    try:
        d = {f: _check(f, v) for f, v in req.model_dump(exclude={"name"}).items()}
        if set(d["primary_muscles"]) & set(d["secondary_muscles"]):
            raise ValueError("a muscle cannot be both primary and secondary")
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=422)
    with closing(_db()) as conn, conn:
        if not conn.execute("SELECT 1 FROM own_exercises WHERE id = ?", (eid,)).fetchone():
            if conn.execute("SELECT 1 FROM exercise_library WHERE lower(name) = lower(?)", (name,)).fetchone():
                return JSONResponse({"error": f"there is already an exercise called {name}"}, status_code=409)
            exercise_library.insert_own(
                conn,
                {
                    "id": eid,
                    "name": name,
                    **d,
                    "bar_kg": exercise_library.usual_bar({"name": name, **d}),
                    "similar": [],
                    "steps": [],
                    "comment": {"en": ""},
                },
            )
            exercise_library.fill(conn)
    return _fetch(eid)


def _uses(conn, name):
    """(number of workouts logged with it, names of the saved workouts that have it)."""
    n = conn.execute(
        "SELECT COUNT(DISTINCT workout_start) FROM sets WHERE json_extract(data, '$.exercise') = ?", (name,)
    ).fetchone()[0]
    return n, [
        t
        for t, data in conn.execute("SELECT name, data FROM templates WHERE deleted = 0")
        if exercise_library.renamed(json.loads(data), lambda x: None if x == name else x)[1]
    ]


def _delete(conn, eid):
    """Deletes an exercise of the user's own; fill() after."""
    conn.execute("DELETE FROM own_exercises WHERE id = ?", (eid,))
    conn.execute("DELETE FROM exercise_edits WHERE id = ?", (eid,))


def delete_unused(conn, eid):
    """Deletes an exercise of the user's own if nothing uses it and it was never edited (undoing an
    import). Returns its name, None if it stays; fill() after."""
    row = conn.execute(
        "SELECT name FROM own_exercises WHERE id = ? AND id NOT IN (SELECT id FROM exercise_edits)", (eid,)
    ).fetchone()
    if not row or any(_uses(conn, row[0])):
        return None
    _delete(conn, eid)
    return row[0]


class Variant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str  # the new exercise's name
    set: dict[str, Any] = {}  # fields that differ from the copied exercise


@router.post("/exercises/{key:path}/variant")
def exercise_variant(key: str, req: Variant):
    """Create an exercise of your own, copied from this one (type, muscles, logged values, texts,
    per side/per hand) under a new name, with req.set's fields changed."""
    name = " ".join(req.name.split())
    if not name or len(name) > NAME_MAX:
        return JSONResponse({"error": "the name must be 1-120 characters"}, status_code=422)
    with closing(_db()) as conn, conn:
        src = exercise_library.find(conn, key)
        if not src:
            return JSONResponse({"error": "no such exercise"}, status_code=404)
        if conn.execute("SELECT 1 FROM exercise_library WHERE lower(name) = lower(?)", (name,)).fetchone():
            return JSONResponse({"error": f"there is already an exercise called {name}"}, status_code=409)
        e = json.loads(conn.execute("SELECT data FROM exercise_library WHERE id = ?", (src[0],)).fetchone()[0])
        eid = CUSTOM + uuid.uuid4().hex[:12]
        d = {
            "id": eid,
            "name": name,
            "variant_of": e["name"],
            **{
                k: e[k]
                for k in (
                    "type",
                    "equipment",
                    "primary_muscles",
                    "secondary_muscles",
                    "fields",
                    "per_side",
                    "per_hand",
                    "bar_kg",
                    "setup",
                    "suggest",
                    "steps",
                )
            },
            "similar": [e["name"]] + [x for x in e["similar"] if x != name],
            "comment": {"en": (e.get("comment") or {}).get("en") or ""},
        }
        try:
            for f, v in req.set.items():
                v = _check(f, v)
                d[f] = {"en": v or ""} if f == "comment" else v
            if "equipment" in req.set and "bar_kg" not in req.set:
                d["bar_kg"] = exercise_library.usual_bar(d)
            both = set(d["primary_muscles"]) & set(d["secondary_muscles"])
            if both:
                raise ValueError(f"a muscle cannot be both primary and secondary: {', '.join(sorted(both))}")
        except ValueError as x:
            return JSONResponse({"error": str(x)}, status_code=422)
        exercise_library.insert_own(conn, d)
        exercise_library.fill(conn)
    return JSONResponse(_fetch(eid), status_code=201)


@router.delete("/exercises/{key:path}")
def exercise_delete(key: str):
    """Delete an exercise of your own that nothing uses (no logged sets, in no workout)."""
    with closing(_db()) as conn, conn:
        found = exercise_library.find(conn, key)
        if not found:
            return JSONResponse({"error": "no such exercise"}, status_code=404)
        eid, name = found
        if not conn.execute("SELECT 1 FROM own_exercises WHERE id = ?", (eid,)).fetchone():
            return JSONResponse({"error": "only exercises you created can be deleted"}, status_code=422)
        n, used = _uses(conn, name)
        if n or used:
            why = ([f"logged in {n} workout{'s' if n > 1 else ''}"] if n else []) + (
                [f"in your workout{'s' if len(used) > 1 else ''} {', '.join(used)}"] if used else []
            )
            return JSONResponse({"error": f"{name} is {' and '.join(why)}"}, status_code=409)
        _delete(conn, eid)
        exercise_library.fill(conn)
    return {"deleted": True, "id": eid, "name": name}
