"""The exercise library: the built-in exercises, the user's own, and the edits to both.

- Built-in: one JSON file per exercise (library/, its README has the format), part of the server and
  never changed by it.
- The user's own: table own_exercises, made as a variant of another exercise or by an import.
- Edits, to either: table exercise_edits (exercise_edits.py), only the fields that differ.

fill() puts the three together in the table exercise_library, which everything reads and which can
be made again at any time: when the server starts, and after every change.

An exercise is its id; the history, the templates and the app go by its name. So when a file gives a
built-in exercise another name, fill() renames it there too, and keeps the old one in former_names:
an app, a link or an imported file that still has the old name (or an old id) finds the exercise.
"""

import json
import os
import re
from datetime import datetime

import analytics

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.getenv("LIBRARY_DIR") or next(
    (d for d in (os.path.join(HERE, "library"), os.path.join(HERE, "..", "library")) if os.path.isdir(d)), "library"
)
BUILTIN = {}  # {id: the file}

# The muscle groups the muscles belong to: an exercise counts for the groups of its primary muscles.
GROUPS = {
    "Abs": ["Abs", "Obliques"],
    "Back": ["Lats", "Lower Back", "Trapezius"],
    "Biceps": ["Biceps"],
    "Calves": ["Calves", "Tibialis anterior"],
    "Chest": ["Chest"],
    "Forearms": ["Forearm Extensors", "Forearm Flexors"],
    "Glutes": ["Abductors", "Glutes"],
    "Hamstrings": ["Adductors", "Hamstrings"],
    "Hip flexor": ["Hip flexor"],
    "Neck": ["Neck"],
    "Quads": ["Quads"],
    "Shoulders": ["Front Deltoids", "Middle Deltoids", "Rear Deltoids", "Rotator Cuff"],
    "Triceps": ["Triceps"],
}
GROUP_OF = {m: g for g, ms in GROUPS.items() for m in ms}
KIND = {"cardio": ["Cardio"], "mobility": ["Mobility & Activation"]}  # the category of the other types


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load(folder=None):
    """Reads the built-in exercises. A file that cannot be read is left out, and said in the log."""
    found = {}
    folder = folder or DIR
    for f in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not f.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, f), encoding="utf-8") as h:
                e = json.load(h)
            _original(e, {})  # has what is needed
            found[e["id"]] = e
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as x:
            print(f"library: {f} is left out: {x!r}", flush=True)
    if not found:
        raise RuntimeError(f"There are no exercises in {os.path.abspath(folder)}")
    BUILTIN.clear()
    BUILTIN.update(found)


def init(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS exercise_library (   -- made by fill(): the version everything reads
            id         TEXT PRIMARY KEY,      -- the file's name, or custom-... for the user's own
            name       TEXT NOT NULL,
            type       TEXT NOT NULL,         -- strength | cardio | mobility
            data       TEXT NOT NULL,         -- the exercise as JSON, edits applied
            original   TEXT NOT NULL,         -- the same without the edits
            changed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS own_exercises (
            id         TEXT PRIMARY KEY,
            name       TEXT NOT NULL,
            data       TEXT NOT NULL,         -- the exercise as created
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS exercise_edits (
            id         TEXT PRIMARY KEY,      -- the exercise
            name       TEXT NOT NULL,         -- its name when edited (for reading the table)
            fields     TEXT NOT NULL,         -- JSON {field: value}: what differs from the original
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS former_names (
            key        TEXT PRIMARY KEY,      -- a name (in lower case) or id an exercise had before
            name       TEXT,                  -- the name as it was; null for an id
            id         TEXT NOT NULL          -- the exercise it is now
        );""")
    fill(conn)


# ---------- an exercise ----------


def groups(muscles):
    return list(dict.fromkeys(GROUP_OF[m] for m in muscles if m in GROUP_OF))


def usual_bar(e):
    """The usual bar's weight, for an exercise loaded with plates on both sides of one."""
    return (10 if re.search(r"\bEZ\b", e["name"]) else 20) if e.get("equipment") == "barbell" else None


def _original(e, names):
    """A library file's exercise as everything reads it. names: {id: name}."""
    return {
        "id": e["id"],
        "name": names.get(e["id"], e["name"]),
        "aliases": e.get("aliases", []),
        "type": e["type"],
        "equipment": e["equipment"],
        "primary_muscles": e["primary_muscles"],
        "secondary_muscles": e["secondary_muscles"],
        "fields": e["fields"],
        "per_side": e["per_side"],
        "per_hand": e["per_hand"],
        "bar_kg": e.get("bar_kg"),
        "setup": e.get("setup", []),
        "suggest": e.get("suggest", True),
        "similar": [names[i] for i in e["similar"] if i in names],
        "steps": e["steps"],
        "comment": {"en": e["comment"]},
        "note": None,
        "youtube": [],
    }


def original(e, edits):
    """The values to go back to: the bar follows the equipment, also an edited one."""
    return {**e, "bar_kg": usual_bar({**e, **edits})} if "equipment" in edits else e


def effective(e, edits):
    """The exercise as everything reads it: the original with the edits on top, and its groups."""
    d = {**original(e, edits), **{k: {"en": v} if k == "comment" else v for k, v in edits.items()}}
    d["muscles"] = groups(d["primary_muscles"])
    d["categories"] = KIND.get(d["type"]) or d["muscles"]
    return d


# ---------- the table ----------


def _names(own, before):
    """{id: name} of the built-in exercises. The user's own go first: a built-in one that would get
    the name of one keeps the name it had, or is left out."""
    taken, out = {n.lower() for n, _ in own.values()}, {}
    for eid, e in BUILTIN.items():
        if eid in own:
            continue
        for name in (e["name"], before.get(eid, (None,))[0]):
            if name and name.lower() not in taken:
                out[eid] = name
                taken.add(name.lower())
                break
    return out


def fill(conn):
    """Makes the table exercise_library, and carries through what changed in the files."""
    own = {i: (n, json.loads(d)) for i, n, d in conn.execute("SELECT id, name, data FROM own_exercises")}
    before = {i: (n, d, o) for i, n, d, o in conn.execute("SELECT id, name, data, original FROM exercise_library")}
    edits = {i: json.loads(f) for i, f in conn.execute("SELECT id, fields FROM exercise_edits")}
    names = _names(own, before)

    renamed = {before[i][0]: n for i, n in names.items() if i in before and before[i][0] != n}
    if renamed:
        rename(conn, renamed)
        for i, n in names.items():
            if i in before and before[i][0] != n:
                add_former(conn, i, before[i][0])

    gone = [i for i in before if i not in names and i not in own]
    if gone:
        used, by_name = (
            used_names(conn),
            {n.lower(): i for i, n in [*names.items(), *((i, n) for i, (n, _) in own.items())]},
        )
        for i in gone:
            name, _, orig = before[i]
            now = by_name.get(name.lower())
            if now:  # the same exercise with another id
                add_former(conn, now, i, is_id=True)
                if i in edits and now not in edits:
                    conn.execute("UPDATE exercise_edits SET id = ? WHERE id = ?", (now, i))
                    edits[now] = edits.pop(i)
            elif i in BUILTIN:
                pass  # left out for one of the user's own
            elif i in edits or name in used:  # no longer in the files, but the user has it
                own[i] = (name, dict(json.loads(orig), custom=True))
                insert_own(conn, own[i][1])
    conn.executemany(
        "DELETE FROM exercise_library WHERE id = ?", [(i,) for i in before if i not in names and i not in own]
    )

    served = {**{i: BUILTIN[i]["name"] for i in BUILTIN}, **names}
    originals = {i: _original(BUILTIN[i], served) for i in names}
    now_called = {
        f.lower(): names.get(i) or (own[i][0] if i in own else None)
        for f, i in conn.execute("SELECT name, id FROM former_names WHERE name IS NOT NULL")
    }
    present = {n for n in names.values()} | {n for n, _ in own.values()}
    current = lambda n: n if n in present else now_called.get((n or "").lower()) or n
    for i, (_, e) in own.items():
        e = {
            "aliases": [],
            "bar_kg": None,
            "setup": [],
            "suggest": True,
            "note": None,
            "youtube": [],
            **e,
            "custom": True,
        }
        e["similar"] = [n for n in dict.fromkeys(current(n) for n in e.get("similar") or []) if n != e["name"]]
        if e.get("variant_of"):
            e["variant_of"] = current(e["variant_of"])
        originals[i] = e
    stamp, rows = now_iso(), []
    for i, o in originals.items():
        d = effective(o, edits.get(i, {}))
        texts = (o["name"], json.dumps(d, ensure_ascii=False), json.dumps(o, ensure_ascii=False))
        if before.get(i) != texts:
            rows.append((i, texts[0], d["type"], texts[1], texts[2], stamp))
    conn.executemany(
        "INSERT OR REPLACE INTO exercise_library (id, name, type, data, original, changed_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    read_flags(conn)


def read_flags(conn):
    """Per side and per hand of every exercise, for counting volume (analytics.volume_factor)."""
    analytics.FLAGS = {
        n: (bool(s), bool(h))
        for n, s, h in conn.execute(
            "SELECT name, json_extract(data, '$.per_side'), json_extract(data, '$.per_hand') FROM exercise_library"
        )
    }


def insert_own(conn, e):
    conn.execute(
        "INSERT INTO own_exercises (id, name, data, created_at) VALUES (?, ?, ?, ?)",
        (e["id"], e["name"], json.dumps(e, ensure_ascii=False), now_iso()),
    )


# ---------- names ----------


def add_former(conn, eid, was, is_id=False):
    conn.execute(
        "INSERT OR REPLACE INTO former_names (key, name, id) VALUES (?, ?, ?)",
        (was.lower(), None if is_id else was, eid),
    )


def former(conn):
    """{id: [the names it had before]}."""
    out = {}
    for n, i in conn.execute("SELECT name, id FROM former_names WHERE name IS NOT NULL ORDER BY name"):
        out.setdefault(i, []).append(n)
    return out


def current(conn):
    """A function that gives an exercise's name today for one it had before; others as they are."""
    names = {n for (n,) in conn.execute("SELECT name FROM exercise_library")}
    was = dict(
        conn.execute(
            "SELECT f.key, l.name FROM former_names f JOIN exercise_library l ON l.id = f.id WHERE f.name IS NOT NULL"
        )
    )
    return lambda n: n if n in names else was.get(n.lower(), n)


def other_names(conn):
    """{name: the exercise's name}: what else exercises are called, and were called before."""
    out = {
        a: n
        for n, al in conn.execute("SELECT name, json_extract(data, '$.aliases') FROM exercise_library")
        for a in json.loads(al or "[]")
    }
    out.update(
        conn.execute(
            "SELECT f.name, l.name FROM former_names f JOIN exercise_library l ON l.id = f.id WHERE f.name IS NOT NULL"
        )
    )
    return out


def find(conn, key):
    """(id, name) of the exercise with this id or name, now or before, in any case. None if none."""
    row = conn.execute(
        "SELECT id, name FROM exercise_library WHERE id = ? OR lower(name) = lower(?) ORDER BY id != ? LIMIT 1",
        (key, key, key),
    ).fetchone()
    return (
        row
        or conn.execute(
            "SELECT l.id, l.name FROM former_names f JOIN exercise_library l ON l.id = f.id WHERE f.key = ?",
            (key.lower(),),
        ).fetchone()
    )


# ---------- renaming in the history and the templates ----------


def renamed(obj, name):
    """obj with name() applied to every "exercise" / "from" / "to", and how many that changed."""
    n = 0

    def walk(x):
        nonlocal n
        if isinstance(x, dict):
            out = {}
            for k, v in x.items():
                if k in ("exercise", "from", "to") and isinstance(v, str):
                    out[k] = name(v)
                    n += out[k] != v
                else:
                    out[k] = walk(v)
            return out
        return [walk(v) for v in x] if isinstance(x, list) else x

    return walk(obj), n


def without_same(swaps):
    """Swaps without those between two names that became one exercise."""
    return [s for s in swaps if s["from"] != s["to"]]


def rename(conn, names, dry_run=False):
    """Renames exercises ({old: new}) in the logged sets, the swaps and the templates (and their
    undo snapshots). The weights and reps stay as they are. Returns what it changed."""
    to = lambda n: names.get(n, n)
    sets = [
        (r, s, d)
        for r, s, d, n in conn.execute("SELECT rowid, workout_start, data, json_extract(data, '$.exercise') FROM sets")
        if n in names
    ]
    swaps, templates = [], []
    for start, sw in conn.execute("SELECT start, swaps FROM workouts WHERE swaps IS NOT NULL"):
        out, n = renamed(json.loads(sw), to)
        if n:
            swaps.append((start, without_same(out)))
    for tid, data, prev in conn.execute("SELECT id, data, prev FROM templates"):
        d, n1 = renamed(json.loads(data), to)
        p, n2 = renamed(json.loads(prev), to) if prev else (None, 0)
        if n1 or n2:
            templates.append((tid, d if n1 else None, p if n2 else None))
    if not dry_run:
        for rowid, _, data in sets:
            d = json.loads(data)
            d["exercise"] = to(d["exercise"])
            conn.execute("UPDATE sets SET data = ? WHERE rowid = ?", (json.dumps(d, ensure_ascii=False), rowid))
        for start, sw in swaps:
            conn.execute(
                "UPDATE workouts SET swaps = ? WHERE start = ?",
                (json.dumps(sw, ensure_ascii=False) if sw else None, start),
            )
        for tid, d, p in templates:
            if p is not None:
                conn.execute("UPDATE templates SET prev = ? WHERE id = ?", (json.dumps(p, ensure_ascii=False), tid))
            if d is not None:  # a new rev: the app pulls the changed template
                rev = conn.execute("SELECT COALESCE(MAX(rev), 0) + 1 FROM templates").fetchone()[0]
                conn.execute(
                    "UPDATE templates SET data = ?, carried_rev = CASE WHEN carried_rev = rev THEN ? "
                    "ELSE carried_rev END, rev = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(d, ensure_ascii=False), rev, rev, now_iso(), tid),
                )
    return {
        "sets": len(sets),
        "workouts": len({s for _, s, _ in sets}),
        "swaps": len(swaps),
        "templates": [t[0] for t in templates],
        "dry_run": dry_run,
    }


def used_names(conn):
    """The exercises in the logged sets, the swaps and the templates that are not deleted."""
    out = {n for (n,) in conn.execute("SELECT DISTINCT json_extract(data, '$.exercise') FROM sets")}

    def add(n):
        out.add(n)
        return n

    for q in ("SELECT swaps FROM workouts WHERE swaps IS NOT NULL", "SELECT data FROM templates WHERE deleted = 0"):
        for (d,) in conn.execute(q):
            renamed(json.loads(d), add)
    return out
