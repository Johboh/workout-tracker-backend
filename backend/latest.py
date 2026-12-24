"""The latest workout, summed up for a quick look or a voice announcement (Home Assistant etc.):
when, what, which muscles, records, what changed since last time, and a ready-made sentence."""

import json
import re
import time
from contextlib import closing
from datetime import datetime

from fastapi import APIRouter

import analytics
import appsync
import body

router = APIRouter()
_db = None

# Muscles -> body regions, in words that read well aloud ("leg day").
REGIONS = {
    "legs": ["Quads", "Hamstrings", "Adductors", "Abductors", "Calves", "Tibialis anterior", "Hip flexor"],
    "glutes": ["Glutes"],
    "back": ["Lats", "Lower Back", "Trapezius"],
    "chest": ["Chest"],
    "shoulders": ["Front Deltoids", "Middle Deltoids", "Rear Deltoids", "Rotator Cuff"],
    "arms": ["Biceps", "Triceps", "Forearm Flexors", "Forearm Extensors"],
    "core": ["Abs", "Obliques"],
    "neck": ["Neck"],
}
REGION_OF = {m: r for r, ms in REGIONS.items() for m in ms}


def init(db):
    global _db
    _db = db


def spoken(name):
    """An exercise name for reading aloud: no parenthesised qualifiers ("Rowing (Machine)")."""
    return re.sub(r"\s*\([^)]*\)", "", name).strip() or name


def _join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _focus(sets_per_muscle):
    """Body regions worked most (primary sets count 1, secondary 0.5): up to 3, those with at least
    a third of the top region's work."""
    score = {}
    for m, s in sets_per_muscle.items():
        r = REGION_OF.get(m)
        if r:
            score[r] = score.get(r, 0) + s["primary"] + 0.5 * s["secondary"]
    if not score:
        return []
    top = max(score.values())
    return [r for r, v in sorted(score.items(), key=lambda kv: -kv[1]) if v >= top / 3][:3]


def _change(kind, now, prev):
    """What changed since the previous session of the exercise: (text, better) or None."""
    if kind == "weighted" and now.get("topWeight") is not None and prev.get("topWeight") is not None:
        dw = now["topWeight"] - prev["topWeight"]
        if dw:
            return f"{'+' if dw > 0 else '-'}{analytics.num(abs(dw))} kg since last time", dw > 0
        dr = now["topReps"] - prev["topReps"]
        if dr:
            return f"{'+' if dr > 0 else '-'}{abs(dr)} rep{'s' if abs(dr) > 1 else ''} at the same weight", dr > 0
    elif kind == "bodyweight" and now.get("maxReps") and prev.get("maxReps"):
        dr = now["maxReps"] - prev["maxReps"]
        if dr:
            return f"{'+' if dr > 0 else '-'}{abs(dr)} rep{'s' if abs(dr) > 1 else ''} since last time", dr > 0
    elif kind == "timed" and now.get("maxSec") and prev.get("maxSec"):
        ds = round(now["maxSec"] - prev["maxSec"])
        if ds:
            t = f"{abs(ds)} s" if abs(ds) < 60 else analytics.clock(abs(ds))
            return f"{t} {'longer' if ds > 0 else 'shorter'} than last time", ds > 0
    elif kind == "carry" and now.get("topWeight") is not None and prev.get("topWeight") is not None:
        dw = now["topWeight"] - prev["topWeight"]
        if dw:
            return f"{'+' if dw > 0 else '-'}{analytics.num(abs(dw))} kg since last time", dw > 0
    elif kind == "cardio":
        same = [k for k in now if re.fullmatch(r"t\d+", k) and k in prev]
        if same:
            k = max(same, key=lambda k: int(k[1:]))
            ds = round(now[k] - prev[k])
            if ds:
                t = f"{abs(ds)} s" if abs(ds) < 60 else analytics.clock(abs(ds))
                return (
                    f"{t} {'faster' if ds < 0 else 'slower'} over {analytics.dist(int(k[1:]) / 1000)} than last time"
                ), ds < 0
    return None


def say(text):
    """Set text for reading aloud: "80 kg x 8" -> "80 kg for 8 reps", "24 kg x 32 m" -> "24 kg for 32 m"."""
    text = re.sub(r" x (\d+)(?!\d)(?! ?m\b)", r" for \1 reps", text)
    return text.replace(" x ", " for ")


def latest(conn, now_ms=None):
    now_ms = now_ms or int(time.time() * 1000)
    row = conn.execute(
        "SELECT start, name, end, source, client_id, template_id, swaps FROM workouts ORDER BY start DESC LIMIT 1"
    ).fetchone()
    if not row:
        return {"found": False}
    start, name, end, source, client_id, template_id, swaps = row
    workouts = analytics.load_workouts(conn)
    w = next((x for x in workouts if x["start"] == start), None)
    if not w:
        return {"found": False}
    earlier = [x for x in workouts if x["start"] < start]
    sessions, kinds = analytics.sessions_by_exercise(earlier)
    instead = {s["to"]: s["from"] for s in json.loads(swaps)} if swaps else {}
    lib = body._library(conn)

    exercises, records = [], []
    for x in w["exercises"]:
        work = [s for s in x["sets"] if not s["warmup"]]
        item = {
            "name": x["name"],
            "spoken": spoken(x["name"]),
            "kind": x["kind"],
            "sets": len(work),
            "summary": analytics.sets_text({"sets": work}) if work else analytics.sets_text(x),
        }
        e = lib.get(x["name"])
        if e:
            item["primary_muscles"], item["secondary_muscles"] = e["primary_muscles"], e["secondary_muscles"]
        if x["name"] in instead:
            item["instead_of"] = instead[x["name"]]
        if x.get("setup"):
            item["setup"] = analytics.setup_text(x["setup"])
        before = sessions.get(x["name"], [])
        m = analytics.session_metrics(x)
        if not before:
            item["first_time"] = True
        elif m:
            # compare with the last session done the same way (straight sets, EMOM, circuit)
            fmt = analytics.session_format(x)
            same = [p for p in before if p["format"] == fmt]
            prev = same[-1] if same else None
            if prev and x["kind"] == "cardio":  # pace only compares at the same distance
                keys = {k for k in m if re.fullmatch(r"t\d+", k)}
                prev = next((p for p in reversed(same) if keys & set(p)), prev)
            ch = _change(x["kind"], m, prev) if prev else None
            if ch:
                item["change"], item["better"] = ch
                now_su, was_su = analytics.setup_text(x.get("setup")), analytics.setup_text(prev["x"].get("setup"))
                if now_su and was_su and now_su != was_su:  # e.g. a steeper bench: worth saying
                    item["change"] += f" ({now_su}, was {was_su.split()[-1]})"
            # a record: better than every earlier session (the first session is only a baseline)
            for key, label, lower, show in analytics.record_defs(x["kind"], before + [m]):
                v = m.get(key)
                vals = [s[key] for s in before if s.get(key) is not None]
                if v is None or not vals:
                    continue
                if (v < min(vals)) if lower else (v > max(vals)):
                    prev = (min if lower else max)((s for s in before if s.get(key) is not None), key=lambda s: s[key])
                    records.append(
                        {
                            "exercise": x["name"],
                            "spoken": spoken(x["name"]),
                            "label": label,
                            "display": show(m),
                            "previous": show(prev),
                        }
                    )
        exercises.append(item)

    sets = [
        (e["exercise"], e, bool(e.get("warmup")))
        for e in (
            json.loads(d)
            for (d,) in conn.execute("SELECT data FROM sets WHERE workout_start = ? ORDER BY idx", (start,))
        )
    ]
    mus = body.muscles(sets, lib)
    focus = _focus(mus["strength"]["sets"])
    cardio = mus["cardio_summary"]
    if not focus and cardio:
        focus = ["cardio"]

    day = w["date"]
    monday = day.toordinal() - day.weekday()
    week = sum(1 for x in workouts if monday <= x["date"].toordinal() <= day.toordinal())
    ended = end if end and end > start else start
    today = datetime.fromtimestamp(now_ms / 1000).date()

    # one plain sentence (or three) for reading aloud
    parts = []
    for it in exercises:
        if it["kind"] == "cardio":
            km = sum(
                (s["km"] or 0)
                for s in next(x for x in w["exercises"] if x["name"] == it["name"])["sets"]
                if not s["warmup"]
            )
            parts.append(f"{analytics.dist(km)} of {it['spoken'].lower()}" if km else it["spoken"])
        else:
            t = it["spoken"]
            if it.get("instead_of"):
                t += f" (instead of {spoken(it['instead_of'])})"
            elif it.get("first_time"):
                t += " (for the first time)"
            parts.append(t)
    mins = round(w["minutes"])
    text = f"{name}" + (f", {mins} minutes" if mins else "") + f": {_join(parts)}."
    if focus and focus != ["cardio"]:
        text += f" Mostly {_join(focus)}."
    first_rec = {}
    for r in records:  # one per exercise: the first (most telling) one
        first_rec.setdefault(r["exercise"], r)

    def rec_text(r):
        return f"{r['spoken']} {say(r['display'])} (before: {say(r['previous'])})"

    if first_rec:
        text += (
            " New record"
            + ("s" if len(first_rec) > 1 else "")
            + ": "
            + _join(rec_text(r) for r in first_rec.values())
            + "."
        )
    better = [it for it in exercises if it.get("better") and it["name"] not in first_rec]
    if better:
        text += (
            " Better than last time: "
            + _join(
                f"{it['spoken']} {it['change'].replace(' since last time', '').replace(' than last time', '')}"
                for it in better
            )
            + "."
        )

    return {
        "found": True,
        "today": day == today,
        "date": day.isoformat(),
        "start_iso": appsync._iso(start),
        "end_iso": appsync._iso(end) if end else None,
        "ended_minutes_ago": max(0, round((now_ms - ended) / 60000)),
        "name": name,
        "source": source,
        "template_id": template_id,
        "duration_min": mins or None,
        "focus": focus,
        "muscles": {
            "primary": mus["strength"]["primary"],
            "secondary": mus["strength"]["secondary"],
            "sets": mus["strength"]["sets"],
        },
        "exercises": exercises,
        "cardio": {"distance_km": cardio["distance_km"], "minutes": cardio["minutes"], "exercises": cardio["exercises"]}
        if cardio
        else None,
        "totals": {
            "exercises": len(exercises),
            "sets": mus["summary"]["sets"],
            "reps": mus["summary"]["reps"],
            "volume_kg": mus["summary"]["volume_kg"],
        },
        "records": records,
        "week": {"workouts": week},
        "summary": text,
    }


@router.get("/workouts/latest")
def workouts_latest():
    """The latest logged workout, summed up (for announcements): check `today` first."""
    with closing(_db()) as conn:
        return latest(conn)
