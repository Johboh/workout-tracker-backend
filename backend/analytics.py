"""Training analytics over the sets in the database.

Used by /stats (the page's stat cards) and by the chat tools. The definitions
match static/app.js: warm-ups never count, volume is kg x reps (bodyweight
exercises: added weight only) x volume_factor (both hands, both sides), est. 1RM
is Epley for sets of up to 12 reps.
"""

import difflib
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Volume counts the weight actually moved. Weights are logged per hand: a dumbbell/kettlebell
# exercise with one in each hand moves twice the logged weight. Unilateral exercises are logged
# per side (reps per leg/arm) and are done on both sides: twice the logged reps.
# Records, est. 1RM and progression keep the logged (per hand, per side) values.
FLAGS = {}  # {name: (per side, per hand)} of the library's exercises (exercise_library.read_flags)
_ONE_SIDE_NAME = re.compile(r"one-arm|one-handed|one-legged|single leg|single-leg|single arm|single-arm", re.I)


# How the equipment was set up for an exercise in a workout: {key: value} on the template's
# exercise and on its logged sets ("setup"). The exercise library says which keys an exercise
# has ("setup": [key]): the bench incline, as the notch counted from the bottom, and a rowing
# machine's damper setting.
SETUP = {
    "incline": {
        "label": "Bench incline",
        "unit": "notch",
        "min": 0,
        "max": 30,
        "help": "the bench's notch, counted from the bottom",
        "text": "bench notch {}",
    },
    "damper": {
        "label": "Damper",
        "unit": "setting",
        "min": 1,
        "max": 10,
        "help": "the rowing machine's damper setting, 1 to 10",
        "text": "damper {}",
    },
}
_SETUP_NAME = re.compile(r"\b(incline|decline)\b", re.I)
_ROWER = re.compile(r"\browing \(machine\)|\browing machine\b|\brower\b|\bergometer\b", re.I)


def default_setup(name):
    """The setup keys of an exercise known only by its name (an import): bench incline for incline/decline
    exercises done on a bench (not push-ups, not the machine press), the damper for a rowing
    machine."""
    name = name or ""
    if _SETUP_NAME.search(name) and not re.search(r"push-up|machine chest press", name, re.I):
        return ["incline"]
    if _ROWER.search(name):
        return ["damper"]
    return []


def check_setup(v):
    """A setup value validated ({key: int}), None when empty; raises ValueError."""
    if v is None:
        return None
    if not isinstance(v, dict):
        raise ValueError('setup must be an object like {"incline": 3}')
    out = {}
    for k, x in v.items():
        d = SETUP.get(k)
        if not d:
            raise ValueError(f"unknown setup {k!r} (known: {', '.join(SETUP)})")
        if x is None:
            continue
        if isinstance(x, bool) or not isinstance(x, int) or not d["min"] <= x <= d["max"]:
            raise ValueError(f"setup {k} must be a whole number from {d['min']} to {d['max']}")
        out[k] = x
    return out or None


def setup_text(setup):
    """ "bench notch 3" for {"incline": 3}, "damper 7" for {"damper": 7}."""
    return ", ".join(SETUP[k]["text"].format(v) if k in SETUP else f"{k} {v}" for k, v in (setup or {}).items())


def default_flags(name):
    """(per_side, per_hand) of an exercise known only by its name: done one side at a time (reps
    logged per side), and one dumbbell/kettlebell in each hand (weight logged per hand)."""
    one_side = bool(_ONE_SIDE_NAME.search(name or ""))
    return one_side, bool(re.search(r"dumbbell|kettlebell", name or "", re.I)) and not one_side


def flags(name):
    """(per_side, per_hand), as the library says."""
    return FLAGS.get(name) or default_flags(name)


def volume_factor(name):
    """How many times the logged kg x reps one set really moved: 2 for a dumbbell/kettlebell
    in each hand, 2 for an exercise done per side (both sides), so 4 for e.g. a Bulgarian
    split squat with a dumbbell in each hand."""
    one_side, two = flags(name)
    return (2 if two else 1) * (2 if one_side else 1)


def load_catalog(conn):
    """{lowercase name: {"name", "type", "muscles"}} of the exercise library."""
    out = {}
    for (d,) in conn.execute("SELECT data FROM exercise_library"):
        e = json.loads(d)
        out[e["name"].lower()] = {"name": e["name"], "type": e["type"], "muscles": e["muscles"]}
    return out


def muscles_of(name, catalog):
    """An exercise's muscle groups (exercise_library.GROUPS): ["Cardio"] for cardio, ["Other"] if
    unknown."""
    e = catalog.get(name.lower()) or {"type": None, "muscles": []}
    return ["Cardio"] if e["type"] == "cardio" else e["muscles"] or ["Other"]


# ---------- formatting ----------


def num(v):
    return f"{v:.1f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def clock(sec):
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def local(ms):
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone()


def day(ms):
    return local(ms).date()


# ---------- loading ----------


def _sec(t):
    if t in (None, ""):
        return None
    total = 0
    for p in str(t).split(":"):
        total = total * 60 + float(p)
    return total


def to_set(e):
    s = {
        "weight": e.get("weight"),
        "reps": e.get("reps"),
        "extra": e.get("extraWeight") or 0,
        "sec": _sec(e.get("time")),
        "km": e.get("distanceKM"),
        "m": e.get("distanceM"),
        "warmup": bool(e.get("warmup")),
        "fail": bool(e.get("fail")),
        "comment": e.get("setComment"),
        "special": e.get("specialset") or "",
        "checked": e.get("checked"),
        "setup": e.get("setup"),
        "hr": e.get("heartRate"),
    }
    if s["km"] is not None:
        s["kind"] = "cardio"
    elif s["m"] is not None and s["reps"] is None and (s["weight"] is not None or s["extra"]):
        s["kind"] = "carry"  # loaded carry: kg x metres (farmers walk, sandbag lunges)
        if s["weight"] is None:
            s["weight"] = s["extra"]
    elif s["m"] is not None and s["reps"] is None:
        s["kind"], s["km"] = "cardio", s["m"] / 1000
    elif s["sec"] is not None and s["reps"] is None:
        s["kind"] = "timed"
    elif s["weight"] is None and (e.get("bodyweight") is not None or s["reps"] is not None):
        s["kind"] = "bodyweight"
    else:
        s["kind"] = "weighted"
    if s["warmup"]:
        s["volume"] = 0
    elif s["kind"] == "weighted":
        s["volume"] = (s["weight"] or 0) * (s["reps"] or 0)
    elif s["kind"] == "bodyweight":
        s["volume"] = s["extra"] * (s["reps"] or 0)
    else:
        s["volume"] = 0
    s["volume"] *= volume_factor(e.get("exercise"))
    return s


def load_workouts(conn):
    """All workouts, oldest first."""
    workouts, by_start = [], {}
    for start, data in conn.execute("SELECT workout_start, data FROM sets ORDER BY workout_start, idx"):
        e = json.loads(data)
        w = by_start.get(start)
        if w is None:
            w = {
                "start": start,
                "end": e.get("end"),
                "name": e.get("workout") or "Workout",
                "comment": e.get("workoutComment"),
                "exercises": [],
                "_ex": {},
                "order": [],
            }
            by_start[start] = w
            workouts.append(w)
        x = w["_ex"].get(e.get("exercise"))
        if x is None:
            x = {"name": e.get("exercise"), "sets": []}
            w["_ex"][x["name"]] = x
            w["exercises"].append(x)
        st = to_set(e)
        x["sets"].append(st)
        w["order"].append((x["name"], st))
    for w in workouts:
        del w["_ex"]
        w["date"] = day(w["start"])
        w["minutes"] = (w["end"] - w["start"]) / 60000 if w["end"] and w["end"] > w["start"] else 0
        w["sets"] = w["volume"] = w["reps"] = 0
        for x in w["exercises"]:
            x["kind"] = Counter(s["kind"] for s in x["sets"]).most_common(1)[0][0]
            x["setup"] = next((s["setup"] for s in reversed(x["sets"]) if s.get("setup")), None)
            for s in x["sets"]:
                if not s["warmup"]:
                    w["sets"] += 1
                    w["volume"] += s["volume"]
                    w["reps"] += s["reps"] or 0
    return workouts


def in_range(workouts, start, end):
    return [w for w in workouts if (start is None or w["date"] >= start) and (end is None or w["date"] <= end)]


# ---------- per-session metrics and records ----------


def session_metrics(x):
    work = [s for s in x["sets"] if not s["warmup"] and s["kind"] == x["kind"] and not s["fail"]]
    m = {}
    if x["kind"] == "weighted":
        for s in work:
            if s["weight"] is None or not s["reps"]:
                continue
            if (
                "topWeight" not in m
                or s["weight"] > m["topWeight"]
                or (s["weight"] == m["topWeight"] and s["reps"] > m["topReps"])
            ):
                m["topWeight"], m["topReps"] = s["weight"], s["reps"]
            e1 = s["weight"] if s["reps"] == 1 else s["weight"] * (1 + s["reps"] / 30) if s["reps"] <= 12 else None
            if e1 is not None and ("e1rm" not in m or e1 > m["e1rm"]):
                m["e1rm"] = round(e1, 1)
    elif x["kind"] == "bodyweight":
        for s in work:
            if s["reps"] and ("maxReps" not in m or s["reps"] > m["maxReps"]):
                m["maxReps"], m["maxRepsExtra"] = s["reps"], s["extra"]
            if s["extra"] > 0 and ("maxExtra" not in m or s["extra"] > m["maxExtra"]):
                m["maxExtra"] = s["extra"]
    elif x["kind"] == "timed":
        for s in work:
            if s["sec"] and ("maxSec" not in m or s["sec"] > m["maxSec"]):
                m["maxSec"] = s["sec"]
    elif x["kind"] == "carry":
        for s in work:
            if s["weight"] is not None and (
                "topWeight" not in m
                or s["weight"] > m["topWeight"]
                or (s["weight"] == m["topWeight"] and s["m"] > m["topWeightM"])
            ):
                m["topWeight"], m["topWeightM"] = s["weight"], s["m"]
            if s["m"] and (
                "maxM" not in m
                or s["m"] > m["maxM"]
                or (s["m"] == m["maxM"] and (s["weight"] or 0) > (m["maxMWeight"] or 0))
            ):
                m["maxM"], m["maxMWeight"] = s["m"], s["weight"]
    else:
        for s in work:
            if s["km"] and ("maxKm" not in m or s["km"] > m["maxKm"]):
                m["maxKm"] = s["km"]
            if s["km"] and s["sec"]:
                k = f"t{round(s['km'] * 1000)}"  # best time per distance, e.g. t5000
                if k not in m or s["sec"] < m[k]:
                    m[k] = s["sec"]
                pace = s["sec"] / (s["km"] * 2)
                if "pace" not in m or pace < m["pace"]:
                    m["pace"], m["paceKm"], m["paceSec"] = pace, s["km"], s["sec"]
    return m or None


# What counts as a record. Est. 1RM is not one (more reps at the same weight is not a record); it is
# still a progress metric (PROGRESS_METRIC) and shown in exercise history.
RECORDS = {
    "weighted": [("topWeight", "Heaviest set", False, lambda m: f"{num(m['topWeight'])} kg x {m['topReps']}")],
    "bodyweight": [
        (
            "maxReps",
            "Most reps",
            False,
            lambda m: f"{m['maxReps']} reps" + (f" (+{num(m['maxRepsExtra'])} kg)" if m["maxRepsExtra"] else ""),
        ),
        ("maxExtra", "Most added weight", False, lambda m: f"+{num(m['maxExtra'])} kg"),
    ],
    "timed": [("maxSec", "Longest", False, lambda m: clock(m["maxSec"]))],
    "carry": [
        ("topWeight", "Heaviest carry", False, lambda m: f"{num(m['topWeight'])} kg x {num(m['topWeightM'])} m"),
        ("maxM", "Longest distance", False, lambda m: f"{num(m['maxM'])} m @ {num(m['maxMWeight'])} kg"),
    ],
    "cardio": [("maxKm", "Longest distance", False, lambda m: dist(m["maxKm"]))],
}
# The metric used for "progress" per kind: (key, label, lower is better)
PROGRESS_METRIC = {
    "weighted": ("e1rm", "Est. 1RM", False),
    "bodyweight": ("maxReps", "Most reps", False),
    "timed": ("maxSec", "Longest", False),
    "carry": ("maxM", "Longest distance", False),
    "cardio": ("pace", "Pace /500 m", True),
}


def session_format(x):
    """How the exercise was done in a session: "" (straight sets), "emom" or "round" (a circuit).
    A hold or a rep count in an EMOM is set by the interval, not a max effort: compare sessions
    only with sessions of the same format."""
    work = [s["special"] for s in x["sets"] if not s["warmup"]] or [s["special"] for s in x["sets"]]
    return Counter(work).most_common(1)[0][0] if work else ""


def sessions_by_exercise(workouts):
    out, kinds = defaultdict(list), {}
    for w in workouts:
        for x in w["exercises"]:
            m = session_metrics(x)
            if m:
                out[x["name"]].append(
                    dict(m, start=w["start"], date=w["date"], workout=w["name"], x=x, format=session_format(x))
                )
                kinds[x["name"]] = x["kind"]
    return out, kinds


def dist(km):
    return f"{num(km)} km" if km >= 1 else f"{round(km * 1000)} m"


def distance_keys(lst):
    """Counter of the distances (t<metres>) with a timed piece, over sessions."""
    return Counter(k for s in lst for k in s if re.fullmatch(r"t\d+", k))


def distance_def(key):
    metres = int(key[1:])
    return (
        key,
        f"Fastest {dist(metres / 1000)}",
        True,
        lambda m: f"{clock(m[key])} ({clock(m[key] / (metres / 500))} /500 m)",
    )


def record_defs(kind, lst):
    """Pace is only comparable at equal distance: cardio gets one record per distance."""
    if kind != "cardio":
        return RECORDS[kind]
    return RECORDS["cardio"] + [distance_def(k) for k in sorted(distance_keys(lst), key=lambda k: int(k[1:]))]


def records(workouts):
    """All-time records per exercise and metric, plus every time each one was beaten."""
    sessions, kinds = sessions_by_exercise(workouts)
    recs = []
    for name, lst in sessions.items():
        for key, label, lower, show in record_defs(kinds[name], lst):
            best, history = None, []
            for s in lst:
                v = s.get(key)
                if v is None:
                    continue
                if best is None or (v < best[key] if lower else v > best[key]):
                    if best is not None:  # the first session is the baseline, not a record
                        history.append({"date": s["date"].isoformat(), "value": show(s)})
                    best = s
            if best:
                recs.append(
                    {
                        "exercise": name,
                        "record": label,
                        "best": show(best),
                        "date": best["date"].isoformat(),
                        "times_beaten": history,
                    }
                )
    return sorted(recs, key=lambda r: r["exercise"])


def blocks(w):
    """For display, in the order done: ("exercise", name, sets) and ("circuit", rounds), where a
    circuit is consecutive special sets ("round") and a round ends when an exercise repeats."""
    out, by_name, circ = [], {}, None
    for name, s in w["order"]:
        if s["special"]:
            if circ is None or circ["special"] != s["special"]:
                circ = {"special": s["special"], "rounds": [[]]}
                out.append(("circuit", circ))
            if any(n == name for n, _ in circ["rounds"][-1]):
                circ["rounds"].append([])
            circ["rounds"][-1].append((name, s))
        else:
            circ = None
            if name not in by_name:
                by_name[name] = {"name": name, "sets": []}
                out.append(("exercise", by_name[name]))
            by_name[name]["sets"].append(s)
    return out


SPECIAL_LABELS = {"round": "Circuit", "emom": "EMOM"}


def special_set(circ):
    """A circuit/EMOM block for the chat tools: type, rounds, timing (EMOM) and the exercises."""
    out = {"type": SPECIAL_LABELS.get(circ["special"], circ["special"]), "rounds": len(circ["rounds"])}
    if circ["special"] == "emom":
        # no interval in the export, but sets are ticked off on the EMOM clock: steady gaps = interval
        ts = [s["checked"] for r in circ["rounds"] for _, s in r if isinstance(s.get("checked"), int)]
        gaps = [(b - a) / 1000 for a, b in zip(ts, ts[1:])]
        if len(gaps) >= 2:
            interval = sorted(gaps)[len(gaps) // 2]
            if interval > 0 and all(abs(g - interval) <= 1 for g in gaps):
                out["interval"] = clock(interval)
                out["duration"] = clock(interval * len(ts))
    out["exercises"] = circuit_text(circ)
    return out


def circuit_text(circ):
    """{exercise: "24 kg x 12, each round" | "R1 ...; R2 ..."} in the order done."""
    names = []
    for r in circ["rounds"]:
        for n, _ in r:
            if n not in names:
                names.append(n)
    out = {}
    for n in names:
        vals = []
        for r in circ["rounds"]:
            sets = [s for m, s in r if m == n]
            vals.append(sets_text({"sets": sets}) if sets else "-")
        out[n] = (
            f"{vals[0]}, each round"
            if len(vals) > 1 and len(set(vals)) == 1
            else "; ".join(f"R{i + 1} {v}" for i, v in enumerate(vals))
        )
    return out


# ---------- set text ----------


def sets_text(x):
    def one(s):
        f = " (failed)" if s["fail"] else ""
        hr = f", {num(s['hr'])} bpm" if s["hr"] else ""
        if s["kind"] == "cardio":
            pace = f", {clock(s['sec'] / (s['km'] * 2))} /500 m" if s["sec"] and s["km"] else ""
            d = f"{num(s['km'])} km" if s["km"] >= 1 else f"{num(round(s['km'] * 1000))} m"
            return d + (f" in {clock(s['sec'])}{pace}" if s["sec"] else "") + hr + f
        if s["kind"] == "carry":
            return f"{num(s['weight'])} kg x {num(s['m'])} m" + f
        if s["kind"] == "timed":
            return clock(s["sec"]) + (f" +{num(s['extra'])} kg" if s["extra"] else "") + hr + f
        if s["kind"] == "bodyweight":
            return f"{s['reps']} reps" + (f" +{num(s['extra'])} kg" if s["extra"] else "") + f
        return f"{num(s['weight']) if s['weight'] is not None else '?'} kg x {s['reps']}" + f

    warm = [one(s) for s in x["sets"] if s["warmup"]]
    work = [one(s) for s in x["sets"] if not s["warmup"]]
    out = (f"warm-up {', '.join(warm)}; " if warm else "") + ", ".join(work)
    setup = setup_text(next((s["setup"] for s in reversed(x["sets"]) if s.get("setup")), None))
    if setup:
        out += f" ({setup})"
    notes = sorted({s["comment"] for s in x["sets"] if s["comment"]})
    return out + (f" (notes: {'; '.join(notes)})" if notes else "")


# ---------- stats ----------


def weekly_target(workouts):
    """Most common number of workouts in a training week (weeks with at least one)."""
    per_week = Counter(w["date"] - timedelta(days=w["date"].weekday()) for w in workouts)
    if not per_week:
        return 1
    return Counter(per_week.values()).most_common(1)[0][0]


def consistency(all_workouts, ws, start, end, today):
    target = weekly_target(all_workouts)
    per_week = Counter(w["date"] - timedelta(days=w["date"].weekday()) for w in all_workouts)
    monday = today - timedelta(days=today.weekday())

    # current streak: the running week counts once it has met the target
    wk = monday if per_week.get(monday, 0) >= target else monday - timedelta(days=7)
    current = 0
    while per_week.get(wk, 0) >= target:
        current += 1
        wk -= timedelta(days=7)

    longest, run, run_start, best_period = 0, 0, None, None
    if per_week:
        wk, last = min(per_week), max(per_week)
        while wk <= last:
            if per_week.get(wk, 0) >= target:
                run_start = wk if run == 0 else run_start
                run += 1
                if run > longest:
                    longest, best_period = run, (run_start, wk + timedelta(days=6))
            else:
                run = 0
            wk += timedelta(days=7)

    days = (end - start).days + 1
    first_week = start - timedelta(days=start.weekday())
    weeks_in_range, hit = 0, 0
    wk = first_week
    while wk <= end:
        if wk + timedelta(days=6) <= today:  # only finished weeks
            weeks_in_range += 1
            hit += per_week.get(wk, 0) >= target
        wk += timedelta(days=7)

    gap = None
    dates = sorted({w["date"] for w in ws})
    for a, b in zip(dates, dates[1:]):
        if gap is None or (b - a).days > gap["days"]:
            gap = {"days": (b - a).days, "from": a.isoformat(), "to": b.isoformat()}

    last = all_workouts[-1]["date"] if all_workouts else None
    return {
        "weekly_target": target,
        "current_streak_weeks": current,
        "longest_streak_weeks": longest,
        "longest_streak": {"from": best_period[0].isoformat(), "to": best_period[1].isoformat()}
        if best_period
        else None,
        "workouts_per_week": round(len(ws) / (days / 7), 1) if days else 0,
        "finished_weeks": weeks_in_range,
        "weeks_hitting_target": hit,
        "days_since_last_workout": (today - last).days if last else None,
        "last_workout": last.isoformat() if last else None,
        "longest_break": gap,
    }


def gains(ws):
    sessions, kinds = sessions_by_exercise(ws)
    out = []
    for name, lst in sessions.items():
        key, label, lower = PROGRESS_METRIC[kinds[name]]
        if kinds[name] == "cardio":  # the time for the most common distance in the range
            common = distance_keys(lst).most_common(1)
            if not common:
                continue
            key = common[0][0]
            label = f"{dist(int(key[1:]) / 1000)} time"
        pts = [s for s in lst if s.get(key) is not None]
        # Same format only (straight sets, EMOM, circuit): the latest session's, else the one
        # with two or more sessions that was done last.
        by_fmt = defaultdict(list)
        for s in pts:
            by_fmt[s["format"]].append(s)
        fmts = [f for f, ss in by_fmt.items() if len(ss) >= 2]
        if not fmts:
            continue
        fmt_ = (
            pts[-1]["format"] if pts and pts[-1]["format"] in fmts else max(fmts, key=lambda f: by_fmt[f][-1]["start"])
        )
        pts = by_fmt[fmt_]
        a, b = pts[0], pts[-1]
        change = (a[key] - b[key]) / a[key] * 100 if lower else (b[key] - a[key]) / a[key] * 100
        fmt = (
            clock
            if kinds[name] in ("timed", "cardio")
            else (lambda v: f"{num(v)} kg")
            if kinds[name] == "weighted"
            else (lambda v: f"{num(v)} m")
            if kinds[name] == "carry"
            else (lambda v: f"{v} reps")
        )
        su = (setup_text(a["x"].get("setup")), setup_text(b["x"].get("setup")))
        out.append(
            {
                "exercise": name,
                "metric": label,
                "sessions": len(pts),
                "format": SPECIAL_LABELS.get(fmt_, fmt_) or None,
                # how the equipment was set up, when it differs between the two (e.g. notch 3 -> 4)
                "setup": {"first": su[0] or None, "last": su[1] or None} if su[0] != su[1] else None,
                "first": {"date": a["date"].isoformat(), "value": fmt(a[key])},
                "last": {"date": b["date"].isoformat(), "value": fmt(b[key])},
                "change_pct": round(change, 1),
            }
        )
    return sorted(out, key=lambda g: -g["change_pct"])


def cardio(ws):
    by = defaultdict(list)
    for w in ws:
        for x in w["exercises"]:
            if x["kind"] == "cardio":
                for s in x["sets"]:
                    if not s["warmup"] and s["km"]:
                        by[x["name"]].append((w, s))
    out = []
    for name, lst in by.items():
        km = sum(s["km"] for _, s in lst)
        timed = [(w, s) for w, s in lst if s["sec"]]
        sec = sum(s["sec"] for _, s in timed)
        dist = Counter(s["km"] for _, s in timed).most_common(1)
        best = None
        if dist:
            same = [(w, s) for w, s in timed if s["km"] == dist[0][0]]
            bw, bs = min(same, key=lambda p: p[1]["sec"])
            best = {
                "distance_km": bs["km"],
                "time": clock(bs["sec"]),
                "pace": clock(bs["sec"] / (bs["km"] * 2)),
                "date": bw["date"].isoformat(),
            }
        common_km = dist[0][0] if dist else None  # first vs last pace: only at the most common distance
        paces = [s["sec"] / (s["km"] * 2) for _, s in timed if s["km"] == common_km]
        out.append(
            {
                "exercise": name,
                "sessions": len({w["start"] for w, _ in lst}),
                "total_km": round(km, 2),
                "total_time": clock(sec) if sec else None,
                "avg_pace": clock(sec / (sum(s["km"] for _, s in timed) * 2)) if timed else None,
                "pace_trend_distance_km": common_km,
                "first_pace": clock(paces[0]) if paces else None,
                "last_pace": clock(paces[-1]) if paces else None,
                "best_at_common_distance": best,
            }
        )
    return out


def timing(ws):
    by_wd, by_hour = [0] * 7, [0] * 24
    minutes_of_day, per_name = [], defaultdict(list)
    for w in ws:
        t = local(w["start"])
        by_wd[t.weekday()] += 1
        by_hour[t.hour] += 1
        minutes_of_day.append(t.hour * 60 + t.minute)
        if w["minutes"]:
            per_name[w["name"]].append(w["minutes"])
    durations = [w["minutes"] for w in ws if w["minutes"]]
    avg = sum(minutes_of_day) / len(minutes_of_day) if minutes_of_day else None
    return {
        "by_weekday": dict(zip(WEEKDAYS, by_wd)),
        "by_hour": by_hour,
        "avg_start": f"{int(avg // 60):02d}:{int(avg % 60):02d}" if avg is not None else None,
        "avg_minutes": round(sum(durations) / len(durations)) if durations else None,
        "per_workout": sorted(
            ({"workout": n, "count": len(v), "avg_minutes": round(sum(v) / len(v))} for n, v in per_name.items()),
            key=lambda r: -r["count"],
        ),
    }


def facts(ws):
    f = {
        "total_volume_kg": round(sum(w["volume"] for w in ws)),
        "total_reps": sum(w["reps"] for w in ws),
        "total_km": 0,
        "total_hours": round(sum(w["minutes"] for w in ws) / 60, 1),
        "most_trained": None,
        "heaviest_lift": None,
        "most_reps_in_a_set": None,
        "longest_workout": None,
    }
    count = Counter()
    for w in ws:
        if w["minutes"] and (f["longest_workout"] is None or w["minutes"] > f["longest_workout"]["minutes"]):
            f["longest_workout"] = {"workout": w["name"], "minutes": round(w["minutes"]), "date": w["date"].isoformat()}
        for x in w["exercises"]:
            count[x["name"]] += 1
            for s in x["sets"]:
                if s["warmup"]:
                    continue
                f["total_km"] += s["km"] or 0
                if (
                    s["kind"] == "weighted"
                    and s["weight"] is not None
                    and s["reps"]
                    and (f["heaviest_lift"] is None or s["weight"] > f["heaviest_lift"]["weight"])
                ):
                    f["heaviest_lift"] = {
                        "exercise": x["name"],
                        "weight": s["weight"],
                        "reps": s["reps"],
                        "date": w["date"].isoformat(),
                    }
                if s["reps"] and (f["most_reps_in_a_set"] is None or s["reps"] > f["most_reps_in_a_set"]["reps"]):
                    f["most_reps_in_a_set"] = {"exercise": x["name"], "reps": s["reps"], "date": w["date"].isoformat()}
    f["total_km"] = round(f["total_km"], 1)
    if count:
        name, n = count.most_common(1)[0]
        f["most_trained"] = {"exercise": name, "sessions": n}
    return f


def muscle_groups(ws, days, catalog):
    """Working sets per muscle: a set counts for every muscle the app lists for its exercise."""
    sets, exs = Counter(), defaultdict(set)
    for w in ws:
        for x in w["exercises"]:
            n = sum(1 for s in x["sets"] if not s["warmup"])
            for g in muscles_of(x["name"], catalog):
                sets[g] += n
                exs[g].add(x["name"])
    weeks = max(days / 7, 1)
    return [
        {"group": g, "sets": n, "sets_per_week": round(n / weeks, 1), "exercises": sorted(exs[g])}
        for g, n in sets.most_common()
    ]


def stats(conn, start, end, today=None):
    """All stat-card data for workouts that started between start and end (dates, inclusive)."""
    today = today or date.today()
    all_ws = load_workouts(conn)
    if start is None:
        start = all_ws[0]["date"] if all_ws else today
    if end is None:
        end = today
    ws = in_range(all_ws, start, end)
    days = (end - start).days + 1
    return {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "days": days,
        "workouts": len(ws),
        "consistency": consistency(all_ws, ws, start, end, today),
        "gains": gains(ws),
        "cardio": cardio(ws),
        "timing": timing(ws),
        "facts": facts(ws),
        "muscle_groups": muscle_groups(ws, days, load_catalog(conn)),
    }


# ---------- exercise lookup (chat) ----------


def _norm(s):
    return re.sub(r"[^a-z0-9 ]", "", s.lower().replace("-", " ")).strip()


def match_exercise(query, names, others=None):
    """-> (name, None) when sure, else (None, [candidates]). others: {another name: name}."""
    q = _norm(query)
    norm = {_norm(n): n for n in names}
    if q in norm:
        return norm[q], None
    alias = {_norm(k): v for k, v in (others or {}).items()}.get(q)
    if alias in names:
        return alias, None
    contains = [n for k, n in norm.items() if q and q in k]
    if len(contains) == 1:
        return contains[0], None
    close = difflib.get_close_matches(q, list(norm), n=5, cutoff=0.5)
    cands = sorted(set(contains) | {norm[c] for c in close})
    if len(cands) == 1:
        return cands[0], None
    return None, cands or sorted(names)
