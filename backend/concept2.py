"""The logbook of a Concept2 monitor (RowErg, SkiErg, BikeErg) into the workouts: LogBook.csv, which the
Concept2 Utility makes from the monitor's USB stick.

The file has all the monitor has ever logged, and does not say which machine an entry is from. An import
has two steps, as in transfer.py: /import/concept2/preview says what each entry looks like, and
/import/concept2 does what was decided for each. An entry is one of these:
- same: here already. Nothing to do.
- update: a set in a workout of that day is this entry, and gets the values it lacks or has otherwise.
- ask: the user has to say what it is: a set of that day, or a workout of its own on one of the machines.
- earlier: imported before and deleted since, or left out before. It stays out unless asked for.

What makes an entry the same as a set, both on the same day (the monitor's clock can be wrong, so the time
of day says nothing):
1. The distance, within 1 %, and the time.
2. The distance, when there are as many such sets as entries, all of one exercise.
3. They are the only entry and the only set on one of the machines that day.

Each entry imported or left out is remembered (table concept2_entries), so it is not imported twice, also
if its workout is edited or deleted later.
"""

import json
import re
import time
from contextlib import closing
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, model_validator

import appsync
import transfer
from appsync import HEART_RATE, error, now_iso
from transfer import Unreadable

router = APIRouter()
_db = None

SOURCE = "concept2"
ROWER, SKI, BIKE = "rowing-machine", "ski-erg", "bike-erg"  # ids in the exercise library
MACHINES = {ROWER: "Rowing", SKI: "Ski Erg", BIKE: "Bike Erg"}  # and what a workout of one is called
CYCLING = "cycling"  # may be done on a BikeErg, or outdoors: only the distance can tell
PACE = "time-per-500"
IMPORTED, LEFT_OUT = "imported", "left out"


def init(db):
    global _db
    _db = db
    with closing(db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS concept2_entries (
            key       TEXT PRIMARY KEY,       -- Entry.key
            done      TEXT NOT NULL,          -- "imported" or "left out"
            import_id INTEGER,                -- the import that did it: undone, the entry is new again
            client_id TEXT,                   -- the workout it is in
            idx       INTEGER                 -- and the set
        )""")


# ---------- reading the file ----------

COLUMNS = ["date", "time of day", "workout name", "time", "meters", "avg spm", "avg heart rate"]


def _seconds(text):
    """ "08:01.0", "1:02:03.4" as seconds."""
    if not re.fullmatch(r"(\d+:){0,2}\d+([.,]\d+)?", text):
        raise ValueError(f"“{text[:40]}” is not a time")
    total = 0.0
    for part in text.replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


def _number(text):
    try:
        return float(text.replace(",", ".") or 0)
    except ValueError:
        raise ValueError(f"“{text[:40]}” is not a number")


def _round(v, digits=0):
    v = round(v, digits)
    return int(v) if v == int(v) else v


def _clock(sec):
    s = int(sec + 0.5)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


class Entry:
    """One piece in the log. ended: when, by the monitor's clock, as epoch ms."""

    def __init__(self, day, clock, sec, metres, rpm, heart_rate, pace, calories_hour):
        self.key = f"{day} {clock} {sec:.1f}s {metres}m"
        self.day = datetime.fromisoformat(day).date()
        self.ended = int(datetime.fromisoformat(f"{day}T{clock}").astimezone().timestamp() * 1000)
        self.start = self.ended - round(sec * 1000)
        self.sec, self.metres, self.rpm, self.heart_rate = sec, metres, rpm, heart_rate
        self.pace, self.calories_hour = pace, calories_hour

    def values(self, bike=False):
        """Its values as a set's. The log has them worked out as for a rowing machine. On a BikeErg a metre
        takes half the work, so its calories are worked out again, and there is no pace per 500 m."""
        rate = self.calories_hour
        if bike:
            rate = 4 * 0.8604 * 2.8 / (2 * self.sec / self.metres) ** 3 + 300
        out = {
            "time": _clock(self.sec),
            "distanceKM": _round(self.metres / 1000, 3),
            "calories": int(rate * self.sec / 3600 + 0.5),
            PACE: None if bike else _round(self.pace, 1),
            "rpm": _round(self.rpm),
            HEART_RATE: _round(self.heart_rate),
        }
        return {k: v for k, v in out.items() if v}


class Log:
    """A file read: .entries {key: Entry}, oldest first, and .unreadable [{"line", "message"}]."""

    def __init__(self, raw):
        text = transfer._text(raw)
        if not transfer.is_concept2(text):
            raise Unreadable("This is not a logbook made by the Concept2 Utility.")
        lines = text.replace("\r\n", "\n").split("\n")
        head = next((x for x in lines if "time of day" in x.lower()), "")
        sep = max(";,\t", key=head.count)
        at = columns = None
        found, self.unreadable = [], []
        for n, line in enumerate(lines, 1):
            row = [v.strip().strip('"') for v in line.split(sep)]
            if at is None:
                columns = [v.lower() for v in row]
                if "time of day" in columns:
                    at = columns.index("time of day") - 1
                    if columns[at : at + len(COLUMNS)] != COLUMNS or not {"/500m", "cal/hr"} <= set(columns):
                        raise Unreadable("The columns of this logbook are not the ones known here.")
                    pace, calories = columns.index("/500m"), columns.index("cal/hr")
                continue
            # A piece has a line with its totals, then one for each split, which has no total time.
            if len(row) <= calories or not row[at + 3]:
                continue
            day, clock, _, total, metres, rpm, heart_rate = row[at : at + len(COLUMNS)]
            try:
                if not re.fullmatch(r"\d{4}-\d\d-\d\d", day) or not re.fullmatch(r"\d\d:\d\d(:\d\d)?", clock):
                    raise ValueError(f"“{day[:20]} {clock[:20]}” is not a date and time like 2026-12-24 06:12")
                e = Entry(
                    day,
                    clock,
                    _seconds(total),
                    int(_number(metres) + 0.5),
                    _number(rpm),
                    _number(heart_rate),
                    _seconds(row[pace] or "0"),
                    _number(row[calories]),
                )
                if not e.sec or not e.metres:
                    raise ValueError("no time or no distance")
                found.append(e)
            except ValueError as x:
                self.unreadable.append({"line": n, "message": str(x)})
        if at is None:
            raise Unreadable("This logbook has no line that names its columns.")
        self.entries = {e.key: e for e in sorted(found, key=lambda e: (e.ended, e.key))}


# ---------- what the entries are ----------


class Set:
    """A set here that was, or may have been, done on one of the machines."""

    def __init__(self, client_id, idx, start, end, name, data, machine):
        self.id = f"{client_id}:{idx}"
        self.client_id, self.idx, self.start, self.end, self.name = client_id, idx, start, end, name
        self.data, self.machine, self.exercise = data, machine, data["exercise"]
        self.day = datetime.fromtimestamp(start / 1000).date()
        self.metres = _round((data.get("distanceKM") or 0) * 1000 + (data.get("distanceM") or 0))
        self.sec = _seconds(data["time"]) if data.get("time") else None

    def as_far(self, e):
        return bool(self.metres) and abs(self.metres - e.metres) <= max(10, e.metres / 100)

    def changes(self, e):
        """{field: [before, after]}: what the entry changes in it. Calories 1 off are the same (the log only
        has them per hour), and so is a time less than a second off."""
        out = {}
        for k, v in e.values(self.machine in (BIKE, CYCLING)).items():
            old = self.data.get(k)
            if k == "distanceKM":
                if self.metres != e.metres:
                    out[k] = [old, v]
                    if self.data.get("distanceM"):
                        out["distanceM"] = [self.data["distanceM"], None]
                continue
            if k == "time":
                same = self.sec is not None and abs(self.sec - e.sec) < 1
            else:
                same = old is not None and abs(old - v) <= {"calories": 1, PACE: 0.1001}.get(k, 0)
            if not same:
                out[k] = [old, v]
        return out


def _match(entries, sets, only):
    """{key: Set} for the entries of a day that are, without a doubt, one of its sets. only: there is one
    entry and one set that day."""
    out, taken = {}, set()

    def take(e, s):
        out[e.key] = s
        taken.add(s.id)

    near = []
    for i, e in enumerate(entries):
        mine = [(abs(s.sec - e.sec), i, j) for j, s in enumerate(sets) if s.as_far(e) and s.sec is not None]
        mine = [x for x in mine if x[0] <= 2]
        if len({sets[j].exercise for *_, j in mine}) == 1:  # as far and as long on two machines: no telling
            near += mine
    for _, i, j in sorted(near):
        if entries[i].key not in out and sets[j].id not in taken:
            take(entries[i], sets[j])

    like = {e.key: [s for s in sets if s.as_far(e) and s.id not in taken] for e in entries if e.key not in out}
    for e in entries:
        mine = like.get(e.key)
        if e.key in out or not mine or len({s.exercise for s in mine}) > 1:
            continue
        ids = {s.id for s in mine}
        rivals = [x for x in entries if x.key in like and ids & {s.id for s in like[x.key]}]
        if len(rivals) == len(mine) and all({s.id for s in like[x.key]} == ids for x in rivals):
            for x, s in zip(rivals, mine):  # both in the order they were done
                take(x, s)

    if only and not out:
        out[entries[0].key] = next(s for s in sets if s.machine != CYCLING)
    return out


class Plan:
    """What each entry of the log is: .status, .set (the one it is, if any) and .options (those it can be),
    all by the entry's key."""

    def __init__(self, conn, log):
        names = dict(
            conn.execute("SELECT id, name FROM exercise_library WHERE id IN (?, ?, ?, ?)", (ROWER, SKI, BIKE, CYCLING))
        )
        self.machines = {i: names[i] for i in MACHINES if i in names}
        machine_of = {n: i for i, n in names.items()}
        days = {}
        for cid, idx, start, end, name, d in conn.execute(
            "SELECT w.client_id, s.idx, w.start, w.end, w.name, s.data FROM sets s "
            "JOIN workouts w ON w.start = s.workout_start ORDER BY w.start, s.idx"
        ):
            data = json.loads(d)
            if data.get("exercise") in machine_of:
                s = Set(cid, idx, start, end, name, data, machine_of[data["exercise"]])
                days.setdefault(s.day, []).append(s)
        self.known = {
            k: (done, cid, idx)
            for k, done, cid, idx in conn.execute(
                "SELECT e.key, e.done, e.client_id, e.idx FROM concept2_entries e "
                "LEFT JOIN imports i ON i.id = e.import_id WHERE i.undone_at IS NULL"
            )
        }
        here, self.workouts = set(), {}
        for cid, start, name in conn.execute("SELECT client_id, start, name FROM workouts ORDER BY start"):
            here.add(cid)
            self.workouts.setdefault(datetime.fromtimestamp(start / 1000).date(), []).append((start, name))

        self.status, self.set, self.options = {}, {}, {}
        settled = set()  # sets that are an entry already
        left, on_day = {}, {}  # by day: the entries to find a set for, and how many there are but for those left out
        for e in log.entries.values():
            done, cid, idx = self.known.get(e.key, (None, None, None))
            on_day[e.day] = on_day.get(e.day, 0) + (done != LEFT_OUT)
            if done == IMPORTED and cid in here:
                self.status[e.key] = "same"
                settled.add(f"{cid}:{idx}")
            elif done == LEFT_OUT:
                self.status[e.key] = "earlier"
            else:
                left.setdefault(e.day, []).append(e)
        for day, entries in left.items():
            free = [s for s in days.get(day, []) if s.id not in settled]
            on_machines = [s for s in days.get(day, []) if s.machine != CYCLING]
            only = len(on_machines) == on_day[day] == 1 and on_machines[0] in free
            for key, s in _match(entries, free, only).items():
                self.set[key] = s
                if key in self.known or not s.changes(log.entries[key]):
                    self.status[key] = "same"
                    settled.add(s.id)
                else:
                    self.status[key] = "update"
            for e in entries:
                self.status.setdefault(e.key, "earlier" if e.key in self.known else "ask")
        for e in log.entries.values():
            if self.status[e.key] != "same":
                near = days.get(e.day, [])
                if datetime.fromtimestamp(e.ended / 1000).hour < 3:  # the workout may have started the day before
                    near = days.get(e.day - timedelta(days=1), []) + near
                self.options[e.key] = [s for s in near if s.id not in settled]


def _read(req):
    return Log(req.raw())


@router.post("/import/concept2/preview")
def concept2_preview(req: transfer.Upload):
    """What the entries of the logbook are. Changes nothing."""
    try:
        log = _read(req)
    except Unreadable as e:
        return error(422, str(e))
    with closing(_db()) as conn:
        plan = Plan(conn, log)
    entries = list(log.entries.values())
    counts = dict.fromkeys(("same", "update", "ask", "earlier"), 0)
    for s in plan.status.values():
        counts[s] += 1
    return {
        "filename": req.filename,
        "entries": len(entries),
        "from": appsync._iso(entries[0].ended) if entries else None,
        "to": appsync._iso(entries[-1].ended) if entries else None,
        "counts": {**counts, "unreadable": len(log.unreadable)},
        "machines": list(plan.machines.values()),
        "rows": [
            {
                "key": e.key,
                "status": plan.status[e.key],
                "before": plan.known.get(e.key, (None,))[0],
                "ended": e.ended,
                "start": e.start,
                "sec": e.sec,
                "metres": e.metres,
                "pace": e.pace or None,
                "rpm": _round(e.rpm) or None,
                "heart_rate": _round(e.heart_rate) or None,
                "workouts": [{"start": s, "name": n} for s, n in plan.workouts.get(e.day, [])],  # of that day
                "set": plan.set[e.key].id if e.key in plan.set else None,
                "sets": [
                    {
                        "id": s.id,
                        "start": s.start,
                        "workout": s.name,
                        "exercise": s.exercise,
                        "metres": s.metres or None,
                        "time": s.data.get("time"),
                        "changes": s.changes(e),
                    }
                    for s in plan.options[e.key]
                ],
            }
            for e in reversed(entries)
            if plan.status[e.key] != "same"
        ],
        "unreadable": log.unreadable[: transfer.LISTED],
    }


# ---------- importing ----------


class Choice(BaseModel):
    """What to do with an entry: one of set, new and skip."""

    model_config = ConfigDict(extra="forbid")
    set: Optional[str] = None  # give its values to this set (an id of the preview)
    new: Optional[str] = None  # a workout of its own, with this exercise (one of the preview's machines)
    start: Optional[int] = None  # when that workout started, epoch ms, if not as in the log
    skip: bool = False  # leave it out, and remember that

    @model_validator(mode="after")
    def _one(self):
        if (self.set is not None) + (self.new is not None) + self.skip != 1:
            raise ValueError("decide one of set, new and skip")
        if self.start is not None and self.new is None:
            raise ValueError("start is for new")
        return self


class ImportLog(transfer.Upload):
    entries: dict[str, Choice]  # by the entry's key; one that is not here is left for another time


def _new_entry(e, machine, exercise, start):
    end = start + round(e.sec * 1000)
    values = {"workout": MACHINES[machine], "start": start, "end": end, "exercise": exercise, "checked": end}
    return appsync._check_entries([{**values, **e.values(machine == BIKE)}])


@router.post("/import/concept2")
def concept2_import(req: ImportLog):
    """Does what was decided for the entries, all of it or nothing."""
    try:
        log = _read(req)
    except Unreadable as e:
        return error(422, str(e))
    with closing(_db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")  # nothing changes between looking and writing
        plan = Plan(conn, log)
        machine_of = {n: i for i, n in plan.machines.items()}
        updates, new, skip, used = [], [], [], set()
        for key, c in req.entries.items():
            e = log.entries.get(key)
            if not e:
                return error(422, f"The logbook has no entry {key[:80]}.")
            if plan.status[key] == "same":
                return error(409, f"The entry {key} is here already. Choose the file again.", entry=key)
            if c.skip:
                skip.append(key)
            elif c.new is not None:
                if c.new not in machine_of:
                    return error(422, f"{c.new[:80]} is not one of the machines.", entry=key)
                start = e.start if c.start is None else c.start
                if not 10**12 <= start <= (time.time() + 2 * 86400) * 1000:
                    return error(422, f"The start of {key} is before 2001 or in the future.", entry=key)
                new.append((start, e, c.new))
            else:
                s = next((s for s in plan.options[key] if s.id == c.set), None)
                if not s:
                    return error(409, "Your workouts have changed since. Choose the file again.", entry=key)
                if s.id in used:
                    return error(422, f"Two entries update the same set in {s.name}.", entry=key)
                used.add(s.id)
                updates.append((e, s, s.changes(e)))
        if not req.entries:
            return error(422, "There is nothing to import.")
        stamp, iid = now_iso(), None
        starts = [s for s, *_ in new] + [s.start for _, s, _ in updates]
        summary = {
            "kind": SOURCE,
            "workouts": len(new),
            "sets": len(new),
            "updates": len(updates),
            "left_out": len(skip),
            "from": appsync._iso(min(starts)) if starts else None,
            "to": appsync._iso(max(starts)) if starts else None,
        }
        remember = [(k, LEFT_OUT, None, None, None) for k in skip]
        if starts:
            iid = transfer.add_import(conn, req.filename, stamp, summary)
            # Those here already are remembered too: they stay away if they are deleted later.
            remember += [
                (k, IMPORTED, None, s.client_id, s.idx)
                for k, s in plan.set.items()
                if plan.status[k] == "same" and k not in plan.known
            ]
        for e, s, changes in updates:
            data = {**s.data, **{k: v for k, (_, v) in changes.items()}}
            conn.execute(
                "UPDATE sets SET data = ? WHERE workout_start = ? AND idx = ?",
                (json.dumps(data, ensure_ascii=False), s.start, s.idx),
            )
            conn.execute(
                "INSERT INTO import_changes (import_id, client_id, idx, changes) VALUES (?, ?, ?, ?)",
                (iid, s.client_id, s.idx, json.dumps(changes, ensure_ascii=False)),
            )
            conn.execute("UPDATE workouts SET updated_at = ? WHERE start = ?", (stamp, s.start))
            remember.append((e.key, IMPORTED, iid, s.client_id, s.idx))
        for start, e, exercise in sorted(new, key=lambda x: (x[0], x[1].key)):
            while conn.execute("SELECT 1 FROM workouts WHERE start = ?", (start,)).fetchone():
                start += 1  # a workout is known by its start
            entries = _new_entry(e, machine_of[exercise], exercise, start)
            cid = transfer.add_workout(conn, iid, stamp, start, entries, SOURCE)
            remember.append((e.key, IMPORTED, iid, cid, 0))
        conn.executemany(
            "INSERT OR REPLACE INTO concept2_entries (key, done, import_id, client_id, idx) VALUES (?, ?, ?, ?, ?)",
            remember,
        )
    return {"id": iid, **summary}
