"""Workouts to and from a CSV file, to move them between apps.

The format: one line per set, the columns appsync.CSV_COLUMNS, which some other training apps export
and import too. Our own columns (OWN) come last and can be left out. A file holds workouts done, not saved workouts
(templates), edits of exercises or notes: it moves the history, it is not a full backup.

An import has two steps, both with the whole file. /import/preview says what it would do and
changes nothing; /import does it, in one transaction: everything or nothing. The rules:
- A workout is known by its start time. One that is here already is never touched.
- A new one that overlaps in time with one that is here may be the same workout from elsewhere:
  it is left out unless asked for.
- A workout with a line that cannot be read is left out whole, so that none is half imported.
- An exercise the library does not have needs a decision: another exercise, a new one of the
  user's own, or leaving its sets out.
Imported workouts have the source "import" and an import_id. An import can be undone: that deletes
its workouts, except those edited since (an edit in the app stores the workout anew, without it).
"""

import base64
import binascii
import bisect
import csv
import difflib
import hashlib
import io
import json
import re
import time
import unicodedata
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, model_validator

import analytics
import appsync
import exercise_edits
import exercise_library
from appsync import CSV_COLUMNS, HEART_RATE, error, now_iso

router = APIRouter()
_db = None

SOURCE = "import"
SETUP = list(analytics.SETUP)  # incline, damper: one column each
OWN = [HEART_RATE] + SETUP
REQUIRED = ("workout", "start", "exercise")
TIMES = ("start", "end", "checked")  # epoch milliseconds
NUMBERS = (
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
    *SETUP,
)
SLIDERS = ("form", "sleep", "calories_2", "stress")
# The columns that say what an exercise is logged with (its "fields").
VALUES = exercise_edits.LOG_FIELDS
MAX_BYTES = 30_000_000
LISTED = 100  # entries of a list in an answer; the counts are complete


def init(db):
    global _db
    _db = db
    with closing(db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS imports (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT,                  -- the file's
            created_at TEXT NOT NULL,
            summary    TEXT NOT NULL,         -- JSON: what /import answered
            exercises  TEXT NOT NULL,         -- JSON: ids of the exercises it created
            undone_at  TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS import_changes (  -- sets of other workouts an import updated
            import_id INTEGER NOT NULL,
            client_id TEXT NOT NULL,          -- the workout
            idx       INTEGER NOT NULL,       -- the set in it
            changes   TEXT NOT NULL,          -- JSON {field: [before, after]}
            PRIMARY KEY (import_id, client_id, idx)
        )""")


# ---------- export ----------


def _csv_value(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


@router.get("/export.csv")
def export_csv(
    start_date: Optional[date] = None, end_date: Optional[date] = None, source: str = "all", own: bool = True
):
    """Workouts as CSV, one line per set, as the import reads it. own: with our own columns
    (heartRate, incline, damper) last."""
    q, args = "SELECT s.data FROM sets s JOIN workouts w ON w.start = s.workout_start WHERE 1=1", []
    if source != "all":
        q += " AND w.source = ?"
        args.append(source)
    if start_date:
        q += " AND w.start >= ?"
        args.append(appsync._local_midnight_ms(start_date))
    if end_date:
        q += " AND w.start < ?"
        args.append(appsync._local_midnight_ms(end_date + timedelta(days=1)))
    q += " ORDER BY w.start DESC, s.idx"
    buf = io.StringIO()
    out = csv.writer(buf, lineterminator="\r\n")
    out.writerow([c if c != "calories_2" else "calories" for c in CSV_COLUMNS] + (OWN if own else []))
    with closing(_db()) as conn:
        for (d,) in conn.execute(q, args):
            e = json.loads(d)
            row = [e.get(c) for c in CSV_COLUMNS]
            if own:
                row += [e.get(HEART_RATE)] + [(e.get("setup") or {}).get(k) for k in SETUP]
            out.writerow([_csv_value(v) for v in row])
    name = f"workouts-{datetime.now():%Y%m%d-%H%M%S}.csv"
    return Response(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# ---------- reading a file ----------

ANY = object()  # any workout name


class Unreadable(Exception):
    """The file as a whole cannot be read. more: what else the answer says."""

    def __init__(self, text, **more):
        super().__init__(text)
        self.more = more


def is_concept2(text):
    """If it is the logbook of a Concept2 monitor, which concept2.py reads."""
    return text.lstrip()[:8].lower() == "concept2"


def _text(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if b"\0" in raw:
        raise Unreadable("This is not a CSV file.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # saved by a spreadsheet on Windows
        return raw.decode("cp1252", errors="replace")


def _number(text, comma):
    if comma:
        text = text.replace(",", ".")
    if not re.fullmatch(r"-?\d+(\.\d+)?([eE]-?\d+)?", text):
        raise ValueError(f"“{text[:40]}” is not a number")
    v = float(text)
    return int(v) if v.is_integer() and abs(v) < 2**53 else v


def _value(column, text, comma):
    text = text if column in ("workout", "exercise", "setComment", "workoutComment") else text.strip()
    if text == "":
        return None
    if column in TIMES:
        if text == "0" and column != "start":
            return None
        if not re.fullmatch(r"\d{13}", text):
            raise ValueError(f"{column} “{text[:40]}” is not a time in milliseconds")
        return int(text)
    if column in appsync.BOOL_COLUMNS:
        if text.lower() not in ("true", "false", "1", "0"):
            raise ValueError(f"{column} “{text[:40]}” is not true or false")
        return text.lower() in ("true", "1")
    if column == "time":
        m = re.fullmatch(r"(\d{1,2}):(\d{2}):(\d{2})", text)
        if not m:
            raise ValueError(f"time “{text[:40]}” is not hours:minutes:seconds")
        return f"{int(m[1]):02d}:{m[2]}:{m[3]}"
    if column in NUMBERS:
        try:
            return _number(text, comma)
        except ValueError as e:
            raise ValueError(f"{column} {e}")
    if column in SLIDERS:
        try:
            return _number(text, comma)
        except ValueError:
            return text
    return text


class File:
    """A file read: .workouts {start: [entries]} in the order of the file, those that are whole;
    .unreadable [{"line", "message"}] and .left_out, the number of workouts left out for them."""

    def __init__(self, raw):
        text = _text(raw)
        if is_concept2(text):
            raise Unreadable("This is the logbook of a Concept2 monitor. Import it on the web page.", kind="concept2")
        head = text.split("\n", 1)[0]
        sep = max(",;\t", key=head.count)
        self.workouts, self.first_line, self.unreadable, self.notes = {}, {}, [], []
        self.sets = self.left_out = 0
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
        try:
            self._read(reader, sep)
        except csv.Error as e:
            raise Unreadable(f"Line {reader.line_num} cannot be read as CSV: {e}.")

    def _read(self, reader, sep):
        comma = sep != ","  # then a comma can be a decimal comma
        header = [h.strip() for h in next(reader, [])]
        columns = []
        for h in header:  # "calories" is there twice: from a cardio machine, eaten
            name = "calories_2" if h == "calories" and "calories" in columns else h
            columns.append(name if name in CSV_COLUMNS + OWN and name not in columns else None)
        missing = [c for c in REQUIRED if c not in columns]
        if missing:
            raise Unreadable(
                "This is not a workout file that can be read here: it has no column "
                f"{' or '.join(missing)}. Its first line must name the columns, as in a file exported from here."
            )
        self.ignored = [h for h, c in zip(header, columns) if c is None and h]
        specials, broken = {}, set()
        lost = None  # after a line whose workout is unknown: (the name on it,) or ANY
        latest = int((time.time() + 2 * 86400) * 1000)
        before = (None, None)  # name and start of the line before
        end_of_last = reader.line_num
        for row in reader:
            line, end_of_last = end_of_last + 1, reader.line_num
            if not any(v.strip() for v in row):
                continue
            self.sets += 1
            e, problems = {}, []
            for c, v in zip(columns, row):
                if c:
                    try:
                        e[c] = _value(c, v, comma)
                    except ValueError as x:
                        problems.append(str(x))
            if len(row) != len(header):
                problems.append(f"{len(row)} values where the first line has {len(header)}")
            start, name = e.get("start"), e.get("workout")
            if start is not None and not 10**12 <= start <= latest:
                problems.append("the start time is " + ("in the future" if start > latest else "before 2001"))
            if not e.get("exercise") and not any(p.startswith("exercise") for p in problems):
                problems.append("no exercise")
            if start is None and not any(p.startswith("start") for p in problems):
                problems.append("no start time")
            # A line that cannot be placed belongs, by its name, to the workout before or after it. One
            # that runs over several lines (a quote too many) may have swallowed sets of both.
            if end_of_last > line and any(
                "\n" in v and (c in ("workout", "exercise") or v.count(sep) >= len(header) // 2)
                for c, v in zip(columns, row)
            ):
                problems.append("a text with whole lines in it")
            swallowed = bool(problems) and end_of_last > line
            if swallowed:
                problems.append(f"it runs on to line {end_of_last}: a quote is missing or one too many")
            if start is not None and before[1] != start and start in self.workouts:
                problems.append("its workout has other sets further up: the sets of a workout have to be together")
            if start is not None and (lost is ANY or lost == (name,)):
                broken.add(start)
            if swallowed or start is None:
                if before[1] is not None and (swallowed or before[0] == name):
                    broken.add(before[1])
                lost = ANY if swallowed else (name,)
            else:
                lost = None
            if start is not None:
                self.workouts.setdefault(start, []).append(e)
                self.first_line.setdefault(start, line)
                before = (name, start)
            if problems:
                self.unreadable.append({"line": line, "message": "; ".join(problems)})
                if start is not None:
                    broken.add(start)
                continue
            e["workout"] = (name or "").strip() or "Workout"
            special = (e.get("specialset") or "").lower()
            if special not in appsync.SPECIAL_SETS:
                specials[special] = specials.get(special, 0) + 1
                special = ""
            e["specialset"] = special or None
            setup = {k: e.pop(k) for k in SETUP if k in e}
            e["setup"] = {k: v for k, v in setup.items() if v is not None} or None
        for special, n in specials.items():
            self.notes.append(f"{n} set{'s' if n > 1 else ''} marked “{special}” become ordinary sets.")
        for start in list(self.workouts):
            if start not in broken:
                try:
                    self.workouts[start] = appsync._check_entries(self.workouts[start])
                    continue
                except ValueError as x:
                    self.unreadable.append(
                        {"line": self.first_line[start], "message": f"the workout that starts here: {x}"}
                    )
            del self.workouts[start]
            self.left_out += 1
        self.columns = {c for c in columns if c} - set(SETUP) | ({"setup"} if set(columns) & set(SETUP) else set())


# ---------- exercises ----------

_WORDS = {"db": "dumbbell", "bb": "barbell", "kb": "kettlebell", "bw": "bodyweight", "ohp": "overhead press"}
_GEAR = {
    "barbell",
    "dumbbell",
    "kettlebell",
    "cable",
    "machine",
    "smith",
    "band",
    "flywheel",
    "bodyweight",
    "landmine",
    "trap",
}


def _fold(name):
    s = unicodedata.normalize("NFKC", name or "").replace("’", "'").replace("‘", "'").replace("–", "-")
    return " ".join(s.lower().split())


def _words(name):
    out = []
    for w in re.findall(r"[^\W_]+", _fold(name)):
        out += _WORDS.get(w, w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w).split()
    return out


class Library:
    def __init__(self, conn):
        self.fields = {
            n: set(json.loads(f))
            for n, f in conn.execute("SELECT name, json_extract(data, '$.fields') FROM exercise_library ORDER BY name")
        }
        self.names = {
            **{_fold(o): n for o, n in exercise_library.other_names(conn).items()},
            **{_fold(n): n for n in self.fields},
        }
        self._words = {n: _words(n) for n in self.fields}

    def find(self, name):
        """The library's own name for it, None if it has none: the same name but for case, spaces
        and the kind of apostrophe, or another name the exercise has or had."""
        if name in self.fields:
            return name
        return self.names.get(_fold(name))

    def similar(self, name, fields):
        """[(score 0-1, name)] of the closest ones, best first. Other equipment is another exercise;
        a name without any means a barbell ("Squat")."""
        want = _words(name)
        gear, plain = _GEAR & set(want), set(want) - {"barbell"}
        rough = []
        for n, have in self._words.items():
            both = len(set(want) & set(have))
            if both:
                rough.append((2 * both / (len(set(want)) + len(set(have))), n))
        rough.sort(key=lambda x: (-x[0], x[1]))
        out = []
        for s, n in rough[:40]:
            ratio = difflib.SequenceMatcher(None, " ".join(sorted(want)), " ".join(sorted(self._words[n]))).ratio()
            has = _GEAR & set(self._words[n])
            score = 0.6 * s + 0.4 * ratio
            if set(self._words[n]) - {"barbell"} == plain:
                score = 0.95
            elif gear and gear <= {"machine", "cable", "bodyweight"} and set(self._words[n]) == plain - gear:
                score = 0.9  # "Leg Extension (Machine)": it always is one
            elif has != gear and (has or gear - {"barbell"}):
                score *= 0.6 if has and gear and not has & gear else 0.85
            out.append((score * (1 if set(fields) <= self.fields[n] else 0.75), n))
        out.sort(key=lambda x: (-x[0], x[1]))
        return [x for x in out if x[0] >= 0.35][:3]


def _filled(entries):
    """The value columns filled in these sets, as an exercise's fields."""
    used = {k for e in entries for k in VALUES if e.get(k) is not None}
    # 0 in these means "not filled in" when nothing else says so
    used -= {k for k in ("rpm", "calories", "time-per-500") if k in used and not any(e.get(k) for e in entries)}
    return [k for k in VALUES if k in used]


# ---------- what an import would do ----------


class Decision(BaseModel):
    """What to do with an exercise the library does not have: one of the three."""

    model_config = ConfigDict(extra="forbid")
    to: Optional[str] = None  # log its sets as this exercise of the library
    create: bool = False  # add it to the library as an exercise of your own
    skip: bool = False  # leave its sets out

    @model_validator(mode="after")
    def _one(self):
        if (self.to is not None) + self.create + self.skip != 1:
            raise ValueError("decide one of to, create and skip")
        return self


def _same(entries, there, columns):
    """If the sets of the file are those of the workout here, in the columns the file has."""
    keys = [c for c in columns if c not in ("start",)]

    def norm(e, k):
        v = e.get(k)
        return (v or "").strip() if k == "workout" else v or None if k in ("setup", "specialset", HEART_RATE) else v

    return len(entries) == len(there) and all(norm(a, k) == norm(b, k) for a, b in zip(entries, there) for k in keys)


class Plan:
    """The workouts of a file sorted by what is to be done with them: .new, .same, .different and
    .overlap, each [(start, entries)], with the library's exercise names where it has them."""

    def __init__(self, conn, file):
        self.library = Library(conn)
        self.new, self.same, self.different, self.overlap = [], [], [], []
        self.matched, self.with_ = {}, {}
        spelled = {}
        self.here = here = {
            s: (e, n) for s, e, n in conn.execute("SELECT start, end, name FROM workouts ORDER BY start")
        }
        spans = sorted((s, e) for s, (e, _) in here.items() if e and e > s)
        starts = [s for s, _ in spans]
        longest = max((e - s for s, e in spans), default=0)
        for start, entries in sorted(file.workouts.items()):
            for e in entries:
                known = self.library.find(e["exercise"])
                if known and known != e["exercise"]:
                    self.matched[e["exercise"]] = known
                # One the library does not have: the same however it is spelled in the file.
                e["exercise"] = known or spelled.setdefault(_fold(e["exercise"]), " ".join(e["exercise"].split()))
            if start in here:
                there = [
                    json.loads(d)
                    for (d,) in conn.execute("SELECT data FROM sets WHERE workout_start = ? ORDER BY idx", (start,))
                ]
                (self.same if _same(entries, there, file.columns) else self.different).append((start, entries))
                continue
            end = entries[0]["end"] or start
            other = None
            for i in range(bisect.bisect_left(starts, start - longest), len(spans)):
                s, e = spans[i]
                if s > max(end, start):
                    break
                if e > start and (s < end or s <= start):
                    other = s
                    break
            if other is None:
                self.new.append((start, entries))
            else:
                self.with_[start] = other
                self.overlap.append((start, entries))

    def unknown(self):
        """{name: [(start, entry)]} of the exercises the library does not have, in the workouts
        that are not here."""
        out = {}
        for start, entries in self.new + self.overlap:
            for e in entries:
                if e["exercise"] not in self.library.fields:
                    out.setdefault(e["exercise"], []).append((start, e))
        return out


def _workout(start, entries, **more):
    return {
        "start": start,
        "start_iso": appsync._iso(start),
        "name": entries[0]["workout"],
        "sets": len(entries),
        **more,
    }


class Upload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str  # the file's bytes, in base64
    filename: Optional[str] = None

    def raw(self):
        try:
            raw = base64.b64decode(self.file, validate=True)
        except (binascii.Error, ValueError):
            raise Unreadable("The file did not arrive whole. Try again.")
        if not raw.strip():
            raise Unreadable("The file is empty.")
        if len(raw) > MAX_BYTES:
            raise Unreadable(f"The file is too large (more than {MAX_BYTES // 1_000_000} MB).")
        return raw

    def read(self):
        return File(self.raw())


@router.post("/import/preview")
def import_preview(req: Upload):
    """What importing the file would do. Changes nothing."""
    try:
        file = req.read()
    except Unreadable as e:
        return error(422, str(e), **e.more)
    with closing(_db()) as conn:
        plan = Plan(conn, file)
    unknown = []
    overlapping = {s for s, _ in plan.overlap}
    for name, uses in sorted(plan.unknown().items(), key=lambda x: (-len(x[1]), x[0])):
        fields = _filled([e for _, e in uses])
        close = plan.library.similar(name, fields)
        can_create = _creatable(plan.library, name)
        sure = close and close[0][0] >= 0.8
        unknown.append(
            {
                "name": name,
                "sets": len(uses),
                "workouts": len({s for s, _ in uses}),
                "fields": fields,
                "suggestions": [n for _, n in close],
                "can_create": can_create,
                "only_in_overlapping": all(s in overlapping for s, _ in uses),
                "default": {"to": close[0][1]} if sure else {"create": True} if can_create else {"skip": True},
            }
        )
    every = sorted(file.workouts)
    return {
        "filename": req.filename,
        "workouts": len(every) + file.left_out,
        "sets": file.sets,
        "from": appsync._iso(every[0]) if every else None,
        "to": appsync._iso(every[-1]) if every else None,
        "counts": {
            "new": len(plan.new),
            "new_sets": sum(len(e) for _, e in plan.new),
            "same": len(plan.same),
            "different": len(plan.different),
            "overlap": len(plan.overlap),
            "unreadable": file.left_out,
            "unreadable_lines": len(file.unreadable),
        },
        "new": [_workout(s, e) for s, e in reversed(plan.new)][:LISTED],
        "different": [_workout(s, e) for s, e in reversed(plan.different)][:LISTED],
        "overlap": [
            _workout(s, e, other={"start": o, "start_iso": appsync._iso(o), "name": plan.here[o][1]})
            for s, e in reversed(plan.overlap)
            for o in [plan.with_[s]]
        ][:LISTED],
        "unreadable": sorted(file.unreadable, key=lambda x: x["line"])[:LISTED],
        "notes": file.notes + ([f"Columns not used: {', '.join(file.ignored[:20])}."] if file.ignored else []),
        "matched": [{"name": a, "to": b} for a, b in sorted(plan.matched.items())],
        "unknown": unknown,
    }


# ---------- importing ----------


def add_import(conn, filename, stamp, summary, exercises=()):
    """Notes an import, so that it can be undone. Returns its id."""
    return conn.execute(
        "INSERT INTO imports (name, created_at, summary, exercises) VALUES (?, ?, ?, ?)",
        (
            (filename or "")[:200] or None,
            stamp,
            json.dumps(summary, ensure_ascii=False),
            json.dumps(list(exercises)),
        ),
    ).lastrowid


def add_workout(conn, iid, stamp, start, entries, source=SOURCE):
    """Writes a new workout of an import. Returns its client_id."""
    h = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    client_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO workouts (start, name, end, hash, updated_at, source, client_id, import_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (start, entries[0]["workout"], entries[0]["end"], h, stamp, source, client_id, iid),
    )
    conn.executemany(
        "INSERT INTO sets (workout_start, idx, data) VALUES (?, ?, ?)",
        [(start, i, json.dumps(e, ensure_ascii=False)) for i, e in enumerate(entries)],
    )
    return client_id


def _creatable(library, name):
    return _fold(name) not in library.names and len(name) <= exercise_edits.NAME_MAX


class Import(Upload):
    exercises: dict[str, Decision] = {}  # the decision for each exercise in the preview's "unknown"
    overlapping: bool = False  # also those that overlap in time with a workout here


@router.post("/import")
def import_file(req: Import):
    """Imports the file's new workouts, all or none."""
    try:
        file = req.read()
    except Unreadable as e:
        return error(422, str(e), **e.more)
    with closing(_db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")  # nothing changes between looking and writing
        plan = Plan(conn, file)
        chosen = plan.new + (plan.overlap if req.overlapping else [])
        names, create = {}, {}
        for name, uses in plan.unknown().items():
            uses = [(s, e) for s, e in uses if req.overlapping or s not in plan.with_]
            if not uses:
                continue
            d = req.exercises.get(name)
            if d is None:
                return error(422, f"There is no decision for the exercise {name}.", exercise=name)
            if d.to is not None:
                if d.to not in plan.library.fields:
                    return error(422, f"The library has no exercise called {d.to}.", exercise=name)
                names[name] = d.to
            elif d.create:
                if not _creatable(plan.library, name):
                    return error(422, f"{name} cannot be created: there is an exercise with that name.", exercise=name)
                names[name] = name
                create[name] = [e for _, e in uses]
            else:
                names[name] = None
        rows, skipped = [], 0
        for start, entries in chosen:
            kept = []
            for e in entries:
                name = names.get(e["exercise"], e["exercise"])
                if name is None:
                    skipped += 1
                else:
                    kept.append(dict(e, exercise=name))
            if kept:
                rows.append((start, kept))
        if not rows:
            return error(422, "There is nothing to import: no new workouts in the file.")
        created = [exercise_edits.create(conn, n, _filled(es)) for n, es in sorted(create.items())]
        stamp = now_iso()
        summary = {
            "workouts": len(rows),
            "sets": sum(len(e) for _, e in rows),
            "skipped_sets": skipped,
            "created_exercises": sorted(create),
            "from": appsync._iso(rows[0][0]),
            "to": appsync._iso(rows[-1][0]),
            "same": len(plan.same),
            "different": len(plan.different),
            "unreadable": file.left_out,
            "overlap_left_out": 0 if req.overlapping else len(plan.overlap),
        }
        iid = add_import(conn, req.filename, stamp, summary, created)
        for start, entries in rows:
            add_workout(conn, iid, stamp, start, entries)
        if created:
            exercise_library.fill(conn)
    return {"id": iid, **summary}


def _restorable(conn, iid):
    """[(the set's rowid, its values before the import)] of the sets it updated that still have the
    values it gave them."""
    out = []
    for client_id, idx, changes in conn.execute(
        "SELECT client_id, idx, changes FROM import_changes WHERE import_id = ?", (iid,)
    ).fetchall():
        row = conn.execute(
            "SELECT s.rowid, s.data FROM sets s JOIN workouts w ON w.start = s.workout_start "
            "WHERE w.client_id = ? AND s.idx = ?",
            (client_id, idx),
        ).fetchone()
        if not row:
            continue
        data, changes = json.loads(row[1]), json.loads(changes)
        if all(data.get(k) == after for k, (_, after) in changes.items()):
            before = {**data, **{k: v for k, (v, _) in changes.items()}}
            if before.get(HEART_RATE) is None:
                before.pop(HEART_RATE, None)
            out.append((row[0], before))
    return out


@router.get("/imports")
def imports():
    """The imports done, newest first. left: how many of its workouts an undo would delete, updates_left:
    how many of the sets it updated would get their values back."""
    with closing(_db()) as conn:
        left = dict(conn.execute("SELECT import_id, COUNT(*) FROM workouts WHERE import_id IS NOT NULL GROUP BY 1"))
        return {
            "imports": [
                {
                    "id": i,
                    "filename": n,
                    "created_at": c,
                    "undone_at": u,
                    "left": left.get(i, 0),
                    "updates_left": 0 if u else len(_restorable(conn, i)),
                    **json.loads(s),
                }
                for i, n, c, s, u in conn.execute(
                    "SELECT id, name, created_at, summary, undone_at FROM imports ORDER BY id DESC"
                )
            ]
        }


@router.post("/imports/{iid}/undo")
def import_undo(iid: int):
    """Deletes the import's workouts, except those edited since, and the exercises it created that
    nothing uses. Sets it updated get their values back, except those that have others by now."""
    with closing(_db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT summary, exercises, undone_at FROM imports WHERE id = ?", (iid,)).fetchone()
        if not row:
            return error(404, "no such import")
        if row[2]:
            return error(409, "that import is already undone")
        n = conn.execute("DELETE FROM workouts WHERE import_id = ?", (iid,)).rowcount  # their sets too
        restored = _restorable(conn, iid)
        conn.executemany(
            "UPDATE sets SET data = ? WHERE rowid = ?", [(json.dumps(d, ensure_ascii=False), r) for r, d in restored]
        )
        removed = [x for x in (exercise_edits.delete_unused(conn, e) for e in json.loads(row[1])) if x]
        conn.execute("UPDATE imports SET undone_at = ? WHERE id = ?", (now_iso(), iid))
        exercise_library.fill(conn)
    summary = json.loads(row[0])
    return {
        "undone": True,
        "id": iid,
        "workouts": n,
        "kept": summary["workouts"] - n,
        "updates": len(restored),
        "updates_kept": summary.get("updates", 0) - len(restored),
        "removed_exercises": removed,
    }
