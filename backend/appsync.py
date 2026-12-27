"""Endpoints for the Android logging app: workout templates, uploading logged workouts, and
the exercise history it prefills from.

Logged workouts are stored as one entry per set, with the columns of the CSV file (CSV_COLUMNS), in
the same tables as the imported workouts, marked source = 'app'. So /data, /stats, the page and the
chat treat them like any other workout, and transfer.py writes them to a CSV file and reads one. Templates (the user's own workout plans) live in their own table.

Offline-first: the app makes the ids (UUIDs) and PUTs whole objects, so a retry after a lost
connection is harmless; templates carry a server revision number for incremental sync.

Carry-over: a workout uploaded with the template it was started from updates that template, so
next time starts from what was done last time in *that* template (never from other templates).
The history keeps every session as it was; the template is "what next time looks like".
"""

import copy
import hashlib
import json
import re
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, field_validator, model_validator

import analytics
import exercise_library

router = APIRouter()
_db = None  # set by init(): a function returning a sqlite3 connection

# The columns of a set, in the order of the CSV file (transfer.py). The file has "calories" twice (from
# the cardio machine, and eaten); the second one is stored as "calories_2".
CSV_COLUMNS = [
    "workout",
    "start",
    "end",
    "exercise",
    "specialset",
    "weight",
    "bodyweight",
    "extraWeight",
    "distanceKM",
    "distanceM",
    "reps",
    "rpm",
    "time-per-500",
    "calories",
    "time",
    "warmup",
    "max",
    "fail",
    "checked",
    "setComment",
    "workoutComment",
    "form",
    "sleep",
    "calories_2",
    "stress",
]
# The average heart rate over the set (beats per minute). It is in an entry only when there is one.
HEART_RATE = "heartRate"
# Where a workout came from: "app" (logged in it), "import" (from a file, transfer.py) or "concept2" (from
# a monitor's logbook, concept2.py). A database may have others, put there by an import of one's own.
APP = "app"
BOOL_COLUMNS = ("warmup", "max", "fail")
SPECIAL_SETS = ("", "round", "emom")
UUID = re.compile(r"^[0-9a-fA-F-]{8,64}$")
TIME = re.compile(r"^\d{2}:\d{2}:\d{2}$")


def init(db):
    global _db
    _db = db
    with closing(db()) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS templates (
                id           TEXT PRIMARY KEY,    -- made by the app (UUID)
                name         TEXT NOT NULL,
                data         TEXT NOT NULL,       -- the template as JSON
                rev          INTEGER NOT NULL,    -- server revision, increases with every change
                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL,
                deleted      INTEGER NOT NULL DEFAULT 0,
                last_done    INTEGER,             -- start (ms) of the workout that last updated it
                carried_from TEXT,                -- client_id of that workout
                carried_rev  INTEGER,             -- rev that update produced (undo only while still current)
                prev         TEXT                 -- JSON {data, last_done} before that update
            )""")


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def error(status, message, **extra):
    return JSONResponse({"error": message, **extra}, status_code=status)


# ---------- templates ----------


class TemplateSet(BaseModel):
    """Planned values of one set; fields as in the CSV export. All optional."""

    model_config = ConfigDict(extra="forbid")
    weight: Optional[float] = None  # kg, per hand for dumbbells/kettlebells
    reps: Optional[int] = None  # per side for one-sided exercises
    extraWeight: Optional[float] = None  # kg added to a bodyweight exercise
    distanceKM: Optional[float] = None  # cardio
    distanceM: Optional[float] = None  # carries (with weight), or cardio in metres
    time: Optional[str] = None  # "HH:MM:SS"
    warmup: bool = False
    max: StrictBool = False  # "max reps" set (the logged `max` column)
    fail: StrictBool = False  # to failure (the logged `fail` column)
    comment: Optional[StrictStr] = None  # set comment (becomes the logged `setComment`)

    @field_validator("time")
    @classmethod
    def _time(cls, v):
        if v is not None and not TIME.match(v):
            raise ValueError('time must be "HH:MM:SS"')
        return v


class TemplateExercise(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exercise: str = Field(min_length=1)  # the app's exercise name, as in /exercises
    sets: list[TemplateSet] = Field(min_length=1)
    note: Optional[str] = None
    setup: Optional[dict[str, Any]] = None  # how the equipment is set up, e.g. {"incline": 3}

    @field_validator("setup")
    @classmethod
    def _setup(cls, v):
        return analytics.check_setup(v)


class TemplateBlock(BaseModel):
    """'exercise': one exercise with its sets. 'circuit' / 'emom': exercises done back to back for
    `rounds` rounds; every exercise has one set per round (len(sets) == rounds). 'emom' also has
    interval_seconds: a new set starts every interval (2 exercises, 5 rounds,
    every 60 s = 10 minutes)."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["exercise", "circuit", "emom"]
    exercises: list[TemplateExercise] = Field(min_length=1)
    rounds: Optional[int] = Field(default=None, ge=1)
    interval_seconds: Optional[int] = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _shape(self):
        if self.type == "exercise":
            if len(self.exercises) != 1 or self.rounds or self.interval_seconds:
                raise ValueError("an 'exercise' block has exactly one exercise and no rounds/interval")
        else:
            if not self.rounds:
                raise ValueError(f"a '{self.type}' block needs rounds")
            if any(len(x.sets) != self.rounds for x in self.exercises):
                raise ValueError(f"in a '{self.type}' block every exercise has one set per round")
            if self.type == "emom" and not self.interval_seconds:
                raise ValueError("an 'emom' block needs interval_seconds")
            if self.type == "circuit" and self.interval_seconds:
                raise ValueError("only 'emom' blocks have interval_seconds")
        return self


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)  # becomes the workout name ("workout" column) when logged
    note: Optional[str] = None
    blocks: list[TemplateBlock] = Field(min_length=1)
    fixed: StrictBool = False  # true: doing this workout never changes it (no carry-over)
    base_rev: Optional[int] = None  # optional: refuse (409) if the server copy changed since

    @model_validator(mode="before")
    @classmethod
    def _drop_server_fields(cls, v):
        """A template as GET returns it may be PUT back: the server's read-only fields are ignored
        (other unknown keys are still refused)."""
        if isinstance(v, dict):
            v = {k: x for k, x in v.items() if k not in SERVER_FIELDS}
        return v


SERVER_FIELDS = {"id", "rev", "created_at", "updated_at", "deleted", "last_done", "can_undo"}


def _template_out(row):
    tid, name, data, rev, created, updated, deleted, last_done, carried_rev, prev = row
    out = {"id": tid, "rev": rev, "created_at": created, "updated_at": updated, "deleted": bool(deleted)}
    if not deleted:
        out.update(json.loads(data))
        out.setdefault("fixed", False)
        out["last_done"] = _iso(last_done) if last_done else None
        out["can_undo"] = bool(prev) and carried_rev == rev
    else:
        out["name"] = name
    return out


TEMPLATE_COLS = "id, name, data, rev, created_at, updated_at, deleted, last_done, carried_rev, prev"


@router.get("/templates")
def templates_list(since_rev: int = 0, include_deleted: bool = False):
    """Templates, by name. since_rev: only those changed after that revision, deleted ones
    included (for incremental sync). rev in the response: the newest revision."""
    with closing(_db()) as conn:
        if since_rev:
            rows = conn.execute(
                f"SELECT {TEMPLATE_COLS} FROM templates WHERE rev > ? ORDER BY rev", (since_rev,)
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {TEMPLATE_COLS} FROM templates "
                + ("" if include_deleted else "WHERE deleted = 0 ")
                + "ORDER BY name COLLATE NOCASE"
            ).fetchall()
        rev = conn.execute("SELECT COALESCE(MAX(rev), 0) FROM templates").fetchone()[0]
    return {"rev": rev, "templates": [_template_out(r) for r in rows]}


@router.get("/templates/from-history")
def templates_from_history(start: Optional[int] = None):
    """A suggested template per workout name logged so far, from its latest session (not saved:
    PUT the ones to keep). Useful to start from imported workouts. start: only the workout
    that started then (epoch ms, as in /data), whatever its name."""
    with closing(_db()) as conn:
        if start is not None:
            latest = conn.execute(
                "SELECT COALESCE(name, 'Workout'), start FROM workouts WHERE start = ?", (start,)
            ).fetchall()
            if not latest:
                return error(404, "no workout started then")
        else:
            latest = conn.execute(
                "SELECT name, MAX(start) FROM workouts WHERE name IS NOT NULL GROUP BY name ORDER BY MAX(start) DESC"
            ).fetchall()
        out = []
        for name, start in latest:
            entries = [
                json.loads(d)
                for (d,) in conn.execute("SELECT data FROM sets WHERE workout_start = ? ORDER BY idx", (start,))
            ]
            out.append(
                {
                    "name": name,
                    "from_workout_start": start,
                    "from_date": datetime.fromtimestamp(start / 1000, UTC).astimezone().date().isoformat(),
                    "blocks": entries_to_blocks(entries),
                }
            )
    return {"templates": out}


@router.get("/templates/{tid}")
def template_get(tid: str):
    with closing(_db()) as conn:
        row = conn.execute(f"SELECT {TEMPLATE_COLS} FROM templates WHERE id = ?", (tid,)).fetchone()
    return _template_out(row) if row else error(404, "no such template")


def _next_rev(conn):
    return conn.execute("SELECT COALESCE(MAX(rev), 0) + 1 FROM templates").fetchone()[0]


@router.put("/templates/{tid}")
def template_put(tid: str, t: Template):
    """Create or replace a template; the id is made by the app (UUID)."""
    if not UUID.match(tid):
        return error(400, "the id must be a UUID")
    stamp = now_iso()
    data = t.model_dump(exclude={"base_rev"}, exclude_none=True)
    with closing(_db()) as conn, conn:
        data = exercise_library.renamed(data, exercise_library.current(conn))[0]
        cur = conn.execute("SELECT rev, created_at FROM templates WHERE id = ?", (tid,)).fetchone()
        if t.base_rev is not None and cur and cur[0] != t.base_rev:
            row = conn.execute(f"SELECT {TEMPLATE_COLS} FROM templates WHERE id = ?", (tid,)).fetchone()
            return error(409, "the template changed on the server since base_rev", current=_template_out(row))
        rev = _next_rev(conn)
        conn.execute(
            "INSERT INTO templates (id, name, data, rev, created_at, updated_at, deleted) "
            "VALUES (?, ?, ?, ?, ?, ?, 0) ON CONFLICT (id) DO UPDATE SET name = excluded.name, "
            "data = excluded.data, rev = excluded.rev, updated_at = excluded.updated_at, deleted = 0",
            (tid, t.name, json.dumps(data, ensure_ascii=False), rev, cur[1] if cur else stamp, stamp),
        )
        row = conn.execute(f"SELECT {TEMPLATE_COLS} FROM templates WHERE id = ?", (tid,)).fetchone()
    return _template_out(row)


@router.post("/templates/{tid}/undo")
def template_undo(tid: str):
    """Undo the last carry-over (the template as it was before the workout that updated it).
    Only while nothing else has changed the template since."""
    with closing(_db()) as conn, conn:
        row = conn.execute(f"SELECT {TEMPLATE_COLS} FROM templates WHERE id = ?", (tid,)).fetchone()
        if not row or row[6]:
            return error(404, "no such template")
        if not _template_out(row)["can_undo"]:
            return error(409, "nothing to undo: no workout has updated it, or it changed since")
        _restore_prev(conn, tid)
        row = conn.execute(f"SELECT {TEMPLATE_COLS} FROM templates WHERE id = ?", (tid,)).fetchone()
    return _template_out(row)


def _restore_prev(conn, tid):
    prev = json.loads(conn.execute("SELECT prev FROM templates WHERE id = ?", (tid,)).fetchone()[0])
    conn.execute(
        "UPDATE templates SET data = ?, name = ?, last_done = ?, rev = ?, updated_at = ?, "
        "prev = NULL, carried_rev = NULL, carried_from = NULL WHERE id = ?",
        (
            json.dumps(prev["data"], ensure_ascii=False),
            prev["data"]["name"],
            prev["last_done"],
            _next_rev(conn),
            now_iso(),
            tid,
        ),
    )


@router.delete("/templates/{tid}")
def template_delete(tid: str):
    """Marks the template deleted (kept as a tombstone so other devices learn about it)."""
    with closing(_db()) as conn, conn:
        if not conn.execute("SELECT 1 FROM templates WHERE id = ?", (tid,)).fetchone():
            return error(404, "no such template")
        rev = _next_rev(conn)
        conn.execute("UPDATE templates SET deleted = 1, rev = ?, updated_at = ? WHERE id = ?", (rev, now_iso(), tid))
    return {"deleted": True, "id": tid, "rev": rev}


def entries_to_blocks(entries):
    """The entries of one workout -> template blocks (planned values = logged values)."""

    def tset(e):
        d = {
            k: e.get(k)
            for k in ("weight", "reps", "extraWeight", "distanceKM", "distanceM", "time")
            if e.get(k) not in (None, "")
        }
        for flag in ("warmup", "max", "fail"):
            if e.get(flag):
                d[flag] = True
        if e.get("setComment"):
            d["comment"] = e["setComment"]
        return d or {"reps": None}

    blocks, i = [], 0
    while i < len(entries):
        e = entries[i]
        special = e.get("specialset") or ""
        if not special:
            name, sets = e["exercise"], []
            while i < len(entries) and entries[i]["exercise"] == name and not entries[i].get("specialset"):
                sets.append(tset(entries[i]))
                i += 1
            if blocks and blocks[-1]["type"] == "exercise" and blocks[-1]["exercises"][0]["exercise"] == name:
                blocks[-1]["exercises"][0]["sets"] += sets
            else:
                blocks.append({"type": "exercise", "exercises": [{"exercise": name, "sets": sets}]})
            setup = next(
                (x.get("setup") for x in reversed(entries[:i]) if x["exercise"] == name and x.get("setup")), None
            )
            if setup:
                blocks[-1]["exercises"][0]["setup"] = setup
            continue
        group = []
        while i < len(entries) and (entries[i].get("specialset") or "") == special:
            group.append(entries[i])
            i += 1
        order, per = [], {}
        for g in group:
            if g["exercise"] not in per:
                order.append(g["exercise"])
                per[g["exercise"]] = []
            per[g["exercise"]].append(tset(g))
        rounds = max(len(v) for v in per.values())
        for v in per.values():  # uneven rounds: repeat the last set
            v += [v[-1]] * (rounds - len(v))
        setups = {g["exercise"]: g["setup"] for g in group if g.get("setup")}
        block = {
            "type": "emom" if special == "emom" else "circuit",
            "rounds": rounds,
            "exercises": [
                dict({"exercise": n, "sets": per[n]}, **({"setup": setups[n]} if n in setups else {})) for n in order
            ],
        }
        if special == "emom":
            checked = sorted(g["checked"] for g in group if isinstance(g.get("checked"), int))
            gaps = sorted(b - a for a, b in zip(checked, checked[1:]) if b > a)
            sec = gaps[len(gaps) // 2] / 1000 if gaps else 60  # median gap between sets
            block["interval_seconds"] = max(15, round(sec / 15) * 15)
        blocks.append(block)
    return blocks


# ---------- carry-over ----------


def _resize(sets, n):
    sets = list(sets[:n])
    while len(sets) < n:
        sets.append(copy.deepcopy(sets[-1]) if sets else {})
    return sets


def _done(s):
    """A set of the workout: logged sets are done; layout sets say so ("done")."""
    return s.get("done", True)


def _undone(s):
    return {k: v for k, v in s.items() if k != "done"}


def _take_setup(tx, lx):
    """The template's exercise takes the setup used, when the exercise was done with one."""
    if lx.get("setup") and any(_done(s) for s in lx["sets"]):
        tx["setup"] = copy.deepcopy(lx["setup"])


def _take_done(tsets, lsets):
    """The template's sets, each set i taking the values of set i of the workout if it was done
    (values, flags, comment; lower as well as higher). The count stays the template's."""
    return [_undone(lsets[i]) if i < len(lsets) and _done(lsets[i]) else t for i, t in enumerate(tsets)]


def _carry_values(tblocks, lblocks):
    """The template's blocks with the values that were done. The shape never changes (sets,
    exercises, order, rounds): set i of an exercise takes the values of set i as done, sets not
    done (skipped) and exercises not done keep theirs, exercises the template doesn't have are
    ignored. lblocks: the workout as logged, or its layout (skipped sets marked done: false). The
    k-th occurrence of an exercise (or of a circuit/EMOM) in the template matches its k-th
    occurrence in the workout."""
    blocks = copy.deepcopy(tblocks)
    logged_ex, logged_special = {}, {}
    for b in lblocks:
        if b["type"] == "exercise":
            logged_ex.setdefault(b["exercises"][0]["exercise"], []).append(b)
        else:
            logged_special.setdefault(b["type"], []).append(b)
    seen_ex, seen_special = {}, {}
    for b in blocks:
        if b["type"] == "exercise":
            x = b["exercises"][0]
            k = seen_ex[x["exercise"]] = seen_ex.get(x["exercise"], -1) + 1
            done = logged_ex.get(x["exercise"], [])
            if k < len(done):
                x["sets"] = _take_done(x["sets"], copy.deepcopy(done[k]["exercises"][0]["sets"]))
                _take_setup(x, done[k]["exercises"][0])
            continue
        k = seen_special[b["type"]] = seen_special.get(b["type"], -1) + 1
        done = logged_special.get(b["type"], [])
        if k >= len(done):
            continue
        lb = done[k]
        by_name = {x["exercise"]: x for x in lb["exercises"]}
        if not any(x["exercise"] in by_name for x in b["exercises"]):
            continue  # a different circuit: leave it alone
        for x in b["exercises"]:
            lx = by_name.get(x["exercise"])
            if lx:
                x["sets"] = _take_done(x["sets"], copy.deepcopy(lx["sets"]))
                _take_setup(x, lx)
    return blocks


def _carry_structure(tblocks, lblocks):
    """The workout becomes the template (exercises added, removed or reordered): its layout as
    the app showed it at the end (skipped sets included, with their planned values) or, without
    one, as logged. Notes and EMOM intervals of the template are kept where they still fit."""
    blocks = copy.deepcopy(lblocks)
    for b in blocks:
        for x in b["exercises"]:
            x["sets"] = [_undone(t) for t in x["sets"]]
    notes = {x["exercise"]: x["note"] for b in tblocks for x in b["exercises"] if x.get("note")}
    intervals = [b["interval_seconds"] for b in tblocks if b["type"] == "emom"]
    for b in blocks:
        for x in b["exercises"]:
            if x["exercise"] in notes:
                x["note"] = notes[x["exercise"]]
        if b["type"] == "emom" and intervals:
            b["interval_seconds"] = intervals.pop(0)
    return blocks


def _occurrences(blocks, name):
    """(block, exercise) pairs for every occurrence of an exercise, in order."""
    return [(b, x) for b in blocks for x in b["exercises"] if x["exercise"] == name]


def _apply_swaps(tblocks, lblocks, swaps):
    """Swaps made during the workout. A temporary one (keep false) puts the template's exercise
    back in the logged blocks, with the template's sets (so the template doesn't change there); a
    kept one renames the exercise in the template, so the swapped-in exercise takes its place.
    The j-th occurrence of `to` in the workout matches the j-th occurrence of `from` in the
    template. Returns (template blocks, logged blocks, report, kept pairs)."""
    tblocks, lblocks = copy.deepcopy(tblocks), copy.deepcopy(lblocks)
    report, kept = [], []
    for s in swaps:
        r = {"from": s.from_, "to": s.to, "keep": s.keep}
        tocc, locc = _occurrences(tblocks, s.from_), _occurrences(lblocks, s.to)
        if not tocc:
            report.append(dict(r, applied=False, reason=f"{s.from_} is not in the template"))
            continue
        if not locc:
            report.append(dict(r, applied=False, reason=f"{s.to} was not logged"))
            continue
        if _occurrences(tblocks, s.to):
            report.append(dict(r, applied=False, reason=f"{s.to} is already in the template"))
            continue
        for (tb, tx), (lb, lx) in zip(tocc, locc):
            if s.keep:
                tx["exercise"] = s.to
                tx.pop("note", None)  # the note and setup were about the old exercise
                tx.pop("setup", None)
                if lx.get("setup"):
                    tx["setup"] = copy.deepcopy(lx["setup"])
                done = [_undone(t) for t in lx["sets"] if _done(t)] or [_undone(t) for t in lx["sets"]]
                tx["sets"] = _resize(copy.deepcopy(done), tb.get("rounds") or len(tx["sets"]))
            else:
                lx["exercise"] = s.from_
                n = lb.get("rounds") or len(tx["sets"])
                lx["sets"] = _resize(copy.deepcopy(tx["sets"]), n)
                lx.pop("setup", None)
                if tx.get("note"):
                    lx["note"] = tx["note"]
                if tx.get("setup"):
                    lx["setup"] = copy.deepcopy(tx["setup"])
        if s.keep:
            kept.append((s.from_, s.to))
        report.append(dict(r, applied=True))
    return tblocks, lblocks, report, kept


def _carry_kept_only(tblocks, lblocks, kept):
    """A fixed template with kept swaps: only the swapped-in exercises change (they take the sets
    as logged; in a circuit, as many as the template's rounds)."""
    blocks = copy.deepcopy(tblocks)
    for _, to in kept:
        for (tb, tx), (_, lx) in zip(_occurrences(blocks, to), _occurrences(lblocks, to)):
            done = [_undone(t) for t in lx["sets"] if _done(t)] or [_undone(t) for t in lx["sets"]]
            n = tb.get("rounds") or len(done)
            tx["sets"] = _resize(copy.deepcopy(done), n)
            _take_setup(tx, lx)
    return blocks


def _carry_over(conn, tid, client_id, start, entries, mode, swaps=(), layout=None):
    """Updates template tid from a workout done from it. Returns what happened, for the response."""
    res = {"id": tid, "updated": False}
    row = conn.execute(
        "SELECT data, rev, deleted, last_done, carried_from, carried_rev, prev FROM templates WHERE id = ?", (tid,)
    ).fetchone()
    if not row or row[2]:
        return dict(res, reason="no such template")
    data, rev, _, last_done, carried_from, carried_rev, prev = row
    data = json.loads(data)
    if mode == "none":
        if swaps:
            res["swaps"] = [
                {"from": s.from_, "to": s.to, "keep": s.keep, "applied": False, "reason": "template_update is none"}
                for s in swaps
            ]
        return dict(res, reason="template_update is none")
    if last_done and start < last_done:
        return dict(res, reason="a later workout already updated it")
    tblocks, lblocks, report, kept = _apply_swaps(data["blocks"], layout or entries_to_blocks(entries), swaps)
    if report:
        res["swaps"] = report
    if mode == "values" and data.get("fixed"):
        if not kept:
            return dict(res, reason="the template is fixed")
        blocks = _carry_kept_only(tblocks, lblocks, kept)
    elif mode == "values":
        blocks = _carry_values(tblocks, lblocks)
    else:
        blocks = _carry_structure(tblocks, lblocks)
    new = dict(data, blocks=blocks)
    try:
        Template.model_validate(new)
    except Exception as e:
        return dict(res, reason=f"the result would not be a valid template: {e}")
    # Re-applying the same workout (edited later) keeps the undo point from before it.
    same_again = carried_from == client_id and carried_rev == rev and prev
    new_prev = prev if same_again else json.dumps({"data": data, "last_done": last_done}, ensure_ascii=False)
    if new == data:
        conn.execute("UPDATE templates SET last_done = ? WHERE id = ?", (start, tid))
        return dict(res, reason="nothing changed", rev=rev)
    new_rev = _next_rev(conn)
    conn.execute(
        "UPDATE templates SET data = ?, rev = ?, updated_at = ?, last_done = ?, carried_from = ?, "
        "carried_rev = ?, prev = ? WHERE id = ?",
        (json.dumps(new, ensure_ascii=False), new_rev, now_iso(), start, client_id, new_rev, new_prev, tid),
    )
    return dict(res, updated=True, rev=new_rev, mode=mode)


# ---------- logged workouts ----------


class WorkoutUpload(BaseModel):
    """A logged workout: its sets as entries with the CSV export's columns (one per set, in order)."""

    entries: list[dict[str, Any]] = Field(min_length=1)
    template_id: Optional[str] = None  # the template it was started from (none: an ad-hoc workout)
    # What the workout does to that template: "values" (default): every exercise done takes the
    # sets as logged; "structure": the template becomes the workout as done (exercises added,
    # removed or reordered too; ask the user first); "none": leave the template alone.
    template_update: Literal["values", "structure", "none"] = "values"
    # Exercises swapped during the workout (the sets are logged under `to`). keep false: just this
    # time, the template keeps `from`; keep true: `to` replaces `from` in the template from now on.
    swaps: list["Swap"] = []
    # The workout as the app showed it when finished, in the template block format: every
    # exercise and set in order, skipped ones included, each set with "done": true | false (done:
    # the logged values; skipped: the planned ones). Lets carry-over tell skipped sets (kept in the
    # template) from deleted ones. Without it the logged sets stand in for it.
    layout: Optional[list[dict[str, Any]]] = None
    # "import": the phone imported it from a file, before it had a server. Counts when the workout is new.
    source: Literal["app", "import"] = APP


class Swap(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    from_: str = Field(alias="from", min_length=1)  # the template's exercise
    to: str = Field(min_length=1)  # the exercise done instead
    keep: StrictBool = False

    @model_validator(mode="after")
    def _differ(self):
        if self.from_ == self.to:
            raise ValueError("from and to are the same exercise")
        return self

    def out(self):
        return {"from": self.from_, "to": self.to, "keep": self.keep}


WorkoutUpload.model_rebuild()


def _check_layout(layout, name):
    """The layout's blocks, validated as a template (done flags apart); raises ValueError."""
    clean = copy.deepcopy(layout)
    for n, b in enumerate(clean, 1):
        for x in b.get("exercises") or []:
            for t in x.get("sets") or []:
                if not isinstance(t, dict) or not isinstance(t.get("done"), bool):
                    raise ValueError(f"layout block {n}: every set needs done: true or false")
                del t["done"]
    try:
        blocks = Template.model_validate({"name": name, "blocks": clean}).model_dump(exclude_none=True)["blocks"]
    except Exception as e:
        raise ValueError(f"layout: {e}")
    for b, lb in zip(blocks, layout):  # the validated sets, with their done flags back
        for x, lx in zip(b["exercises"], lb["exercises"]):
            for t, lt in zip(x["sets"], lx["sets"]):
                t["done"] = lt["done"]
    return blocks


def _check_entries(entries):
    """Validates the entries of one workout; returns them with every column present."""
    out = []
    first = entries[0]
    for n, e in enumerate(entries, 1):
        unknown = set(e) - set(CSV_COLUMNS) - {"start_iso", "end_iso", "checked_iso", "setup", HEART_RATE}
        if unknown:
            raise ValueError(f"entry {n}: unknown columns {sorted(unknown)}")
        r = {c: e.get(c) for c in CSV_COLUMNS}
        if not isinstance(r["workout"], str) or not r["workout"].strip():
            raise ValueError(f"entry {n}: workout (name) is required")
        if not isinstance(r["start"], int) or r["start"] < 10**12:
            raise ValueError(f"entry {n}: start must be epoch milliseconds")
        if r["end"] is not None and (not isinstance(r["end"], int) or r["end"] < r["start"]):
            raise ValueError(f"entry {n}: end must be epoch milliseconds after start")
        if not isinstance(r["exercise"], str) or not r["exercise"].strip():
            raise ValueError(f"entry {n}: exercise is required")
        for k in ("workout", "start", "end", "workoutComment", "form", "sleep", "stress"):
            if r[k] != first.get(k):
                raise ValueError(f"entry {n}: {k} differs from the first entry (one workout per upload)")
        if (r["specialset"] or "") not in SPECIAL_SETS:
            raise ValueError(f"entry {n}: specialset must be empty, 'round' or 'emom'")
        r["specialset"] = r["specialset"] or None
        try:
            setup = analytics.check_setup(e.get("setup"))
        except ValueError as x:
            raise ValueError(f"entry {n}: {x}")
        if setup:
            r["setup"] = setup
        for k in BOOL_COLUMNS:
            r[k] = bool(r[k])
        if r["time"] is not None and not TIME.match(str(r["time"])):
            raise ValueError(f'entry {n}: time must be "HH:MM:SS"')
        if r["checked"] is not None and not isinstance(r["checked"], int):
            raise ValueError(f"entry {n}: checked must be epoch milliseconds or null")
        for k in (
            "weight",
            "bodyweight",
            "extraWeight",
            "distanceKM",
            "distanceM",
            "reps",
            "rpm",
            "time-per-500",
            "calories",
            "calories_2",
        ):
            if r[k] is not None and (isinstance(r[k], bool) or not isinstance(r[k], (int, float))):
                raise ValueError(f"entry {n}: {k} must be a number or null")
        hr = e.get(HEART_RATE)
        if hr is not None and (isinstance(hr, bool) or not isinstance(hr, (int, float)) or not 0 <= hr <= 300):
            raise ValueError(f"entry {n}: {HEART_RATE} must be a number from 0 to 300, or null")
        if hr:  # 0 and null: not measured
            r[HEART_RATE] = hr
        out.append(r)
    return out


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone().isoformat(timespec="seconds")


def _summary(conn, start, name, end, source, client_id, template_id=None, swaps=None):
    ex, sets = [], 0
    for (d,) in conn.execute("SELECT data FROM sets WHERE workout_start = ? ORDER BY idx", (start,)):
        e = json.loads(d)
        sets += 1
        if e.get("exercise") not in ex:
            ex.append(e.get("exercise"))
    return {
        "start": start,
        "start_iso": _iso(start),
        "end": end,
        "end_iso": _iso(end) if end else None,
        "name": name,
        "source": source,
        "client_id": client_id,
        "template_id": template_id,
        "exercises": ex,
        "sets": sets,
        "swaps": json.loads(swaps) if swaps else [],
    }


def _local_midnight_ms(d):
    return int(datetime(d.year, d.month, d.day).astimezone().timestamp() * 1000)


@router.get("/workouts")
def workouts_list(
    start_date: Optional[date] = None, end_date: Optional[date] = None, source: Optional[str] = None, limit: int = 50
):
    """Logged workouts, newest first: summaries (use /workouts/{start} for the sets). total: how
    many there are, so that the app knows whether limit cut the list."""
    q, args = " FROM workouts WHERE 1=1", []
    if start_date:
        q += " AND start >= ?"
        args.append(_local_midnight_ms(start_date))
    if end_date:
        q += " AND start < ?"
        args.append(_local_midnight_ms(end_date + timedelta(days=1)))
    if source:
        q += " AND source = ?"
        args.append(source)
    with closing(_db()) as conn:
        total = conn.execute("SELECT COUNT(*)" + q, args).fetchone()[0]
        rows = conn.execute(
            "SELECT start, name, end, source, client_id, template_id, swaps" + q + " ORDER BY start DESC LIMIT ?",
            args + [max(1, min(limit, 100_000))],
        ).fetchall()
        return {"workouts": [_summary(conn, *r) for r in rows], "total": total}


def _find(conn, key):
    col = "start" if key.isdigit() else "client_id"
    return conn.execute(
        f"SELECT start, name, end, source, client_id, template_id, swaps FROM workouts WHERE {col} = ?",
        (int(key) if key.isdigit() else key,),
    ).fetchone()


@router.get("/workouts/{key}")
def workout_get(key: str):
    """One workout by start (epoch ms) or by the app's client_id, with all its entries."""
    with closing(_db()) as conn:
        row = _find(conn, key)
        if not row:
            return error(404, "no such workout")
        entries = [
            json.loads(d)
            for (d,) in conn.execute("SELECT data FROM sets WHERE workout_start = ? ORDER BY idx", (row[0],))
        ]
        return dict(_summary(conn, *row), entries=entries)


@router.put("/workouts/{client_id}")
def workout_put(client_id: str, w: WorkoutUpload):
    """Save a workout logged in the app (create or replace; safe to retry). The start may change
    on a later PUT (edited start time): the old copy is replaced. Replacing an imported workout
    (edited in the app) keeps its source, but no longer belongs to its import (undoing it keeps this)."""
    if not UUID.match(client_id):
        return error(400, "client_id must be a UUID")
    try:
        entries = _check_entries(w.entries)
    except ValueError as e:
        return error(422, str(e))
    start, name, end = entries[0]["start"], entries[0]["workout"], entries[0]["end"]
    tid = w.template_id or None
    # the template fields count as content: a re-upload that only changes them is applied again
    layout = None
    if w.layout is not None:
        try:
            layout = _check_layout(w.layout, name)
        except ValueError as e:
            return error(422, str(e))
    swaps = [s.out() for s in w.swaps]
    names = {e["exercise"] for e in entries}
    if any(s["to"] not in names for s in swaps):
        return error(422, "every swap's `to` must be an exercise logged in the workout")
    key = entries if not tid else [entries, tid, w.template_update]
    if swaps or layout:
        key = [entries, tid, w.template_update, swaps] + ([layout] if layout else [])
    h = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
    with closing(_db()) as conn, conn:
        clash = conn.execute("SELECT source, client_id FROM workouts WHERE start = ?", (start,)).fetchone()
        if clash and clash[1] != client_id:
            return error(409, "another workout already starts at this exact time", source=clash[0])
        old = conn.execute("SELECT start, hash, source FROM workouts WHERE client_id = ?", (client_id,)).fetchone()
        created = old is None
        if old and old[0] == start and old[1] == h:
            return {"saved": True, "created": False, "changed": False, "client_id": client_id, "start": start}
        # an app that has not heard of a new name yet
        name_now = exercise_library.current(conn)
        entries, swaps, layout = (exercise_library.renamed(x, name_now)[0] for x in (entries, swaps, layout))
        swaps = exercise_library.without_same(swaps)
        if old:
            conn.execute("DELETE FROM workouts WHERE start = ?", (old[0],))  # sets go with it (cascade)
        conn.execute(
            "INSERT INTO workouts (start, name, end, hash, updated_at, source, client_id, template_id, swaps) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                start,
                name,
                end,
                h,
                now_iso(),
                old[2] if old else w.source,
                client_id,
                tid,
                json.dumps(swaps, ensure_ascii=False) if swaps else None,
            ),
        )
        conn.executemany(
            "INSERT INTO sets (workout_start, idx, data) VALUES (?, ?, ?)",
            [(start, i, json.dumps(r, ensure_ascii=False)) for i, r in enumerate(entries)],
        )
        carried = (
            _carry_over(
                conn, tid, client_id, start, entries, w.template_update, [Swap.model_validate(s) for s in swaps], layout
            )
            if tid
            else None
        )
    out = {"saved": True, "created": created, "changed": True, "client_id": client_id, "start": start}
    if carried:
        out["template"] = carried
    return JSONResponse(out, status_code=201 if created else 200)


@router.delete("/workouts/{client_id}")
def workout_delete(client_id: str):
    """Delete a workout, by client_id or start: the app's own and imported ones alike."""
    with closing(_db()) as conn, conn:
        row = _find(conn, client_id)
        if not row:
            return error(404, "no such workout")
        conn.execute("DELETE FROM workouts WHERE start = ?", (row[0],))
        # it updated a template, and nothing has changed that template since: take the update back
        reverted = None
        t = conn.execute(
            "SELECT id FROM templates WHERE carried_from = ? AND carried_rev = rev "
            "AND prev IS NOT NULL AND deleted = 0",
            (row[4],),
        ).fetchone()
        if t:
            _restore_prev(conn, t[0])
            reverted = t[0]
    out = {"deleted": True, "client_id": row[4], "start": row[0]}
    if reverted:
        out["template_reverted"] = reverted
    return out


# ---------- exercise history (for prefilling values) ----------

# The columns a set can carry values in. Which of them an exercise uses (its input fields) is not
# in the exercise library; logged_fields() takes it from the latest logged set of each exercise.
VALUE_COLUMNS = (
    "weight",
    "bodyweight",
    "extraWeight",
    "distanceKM",
    "distanceM",
    "reps",
    "rpm",
    "time-per-500",
    "calories",
    HEART_RATE,
    "time",
)


def logged_fields(conn):
    """{exercise name: the value columns filled in its latest logged set}. Heart rate is seldom
    measured, so main.catalog_rows adds it from the exercise's own fields."""
    out = {}
    for (d,) in conn.execute("SELECT data FROM sets ORDER BY workout_start DESC, idx DESC"):
        e = json.loads(d)
        name = e.get("exercise")
        if name and name not in out:
            out[name] = [c for c in VALUE_COLUMNS if e.get(c) not in (None, "")]
    return out


@router.get("/exercises/history")
def exercise_history(name: str, limit: int = 3):
    """The latest sessions of one exercise (exact app name), newest first, with their sets as
    entries: for showing "last time" and prefilling weights while logging."""
    with closing(_db()) as conn:
        name = exercise_library.current(conn)(name)
        rows = conn.execute(
            "SELECT s.workout_start, w.name, s.data FROM sets s JOIN workouts w ON w.start = s.workout_start "
            "WHERE json_extract(s.data, '$.exercise') = ? ORDER BY s.workout_start DESC, s.idx",
            (name,),
        ).fetchall()
    sessions = []
    for start, wname, d in rows:
        if not sessions or sessions[-1]["start"] != start:
            if len(sessions) == max(1, min(limit, 50)):
                break
            sessions.append({"start": start, "start_iso": _iso(start), "workout": wname, "sets": []})
        sessions[-1]["sets"].append(json.loads(d))
    return {"exercise": name, "sessions": sessions}


@router.get("/bodyweight")
def bodyweight():
    """The latest body weight logged with a bodyweight exercise (the 'bodyweight' column the
    app should fill in for bodyweight exercises), or null."""
    with closing(_db()) as conn:
        row = conn.execute(
            "SELECT s.workout_start, json_extract(s.data, '$.bodyweight') FROM sets s "
            "WHERE json_extract(s.data, '$.bodyweight') IS NOT NULL "
            "ORDER BY s.workout_start DESC LIMIT 1"
        ).fetchone()
    return {"bodyweight": row[1] if row else None, "date": _iso(row[0])[:10] if row else None}
