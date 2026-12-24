"""Body figures: which muscles an exercise, a workout or a template works, drawn on a front and
back body (one SVG, both views side by side), plus the numbers for a workout summary.

The figure's path data is from react-muscle-highlighter (MIT, see body_shapes.json for the
licence). Its regions are coarser than the exercise library's 23 muscles, so several muscles
share a region (REGIONS). Primary muscles are drawn strong, secondary ones light; strength
exercises in teal, cardio in blue (mobility exercises are not drawn), like the app.
"""

import hashlib
import json
import os
from contextlib import closing
from datetime import date, datetime, timedelta
from typing import Literal, Optional
from urllib.parse import quote, urlencode
from xml.sax.saxutils import escape

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

import analytics
import exercise_library

router = APIRouter()
_db = None
_SHAPES = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "body_shapes.json")))
W, H = _SHAPES["viewbox_side"]

# Exercise library muscle -> the figure's regions (view, region). A muscle without its own
# region is drawn on the nearest one: rotator cuff on the back of the shoulder, hip flexor on the
# front of the hip (inner thigh), abductors on the glutes.
REGIONS = {
    "Chest": [("front", "chest")],
    "Front Deltoids": [("front", "deltoids")],
    "Middle Deltoids": [("front", "deltoids"), ("back", "deltoids")],
    "Rear Deltoids": [("back", "deltoids")],
    "Rotator Cuff": [("back", "deltoids")],
    "Trapezius": [("front", "trapezius"), ("back", "trapezius")],
    "Lats": [("back", "upper-back")],
    "Lower Back": [("back", "lower-back")],
    "Neck": [("front", "neck"), ("back", "neck")],
    "Biceps": [("front", "biceps")],
    "Triceps": [("front", "triceps"), ("back", "triceps")],
    "Forearm Flexors": [("front", "forearm")],
    "Forearm Extensors": [("back", "forearm")],
    "Abs": [("front", "abs")],
    "Obliques": [("front", "obliques")],
    "Glutes": [("back", "gluteal")],
    "Abductors": [("back", "gluteal")],
    "Hip flexor": [("front", "adductors")],
    "Adductors": [("front", "adductors"), ("back", "adductors")],
    "Quads": [("front", "quadriceps")],
    "Hamstrings": [("back", "hamstring")],
    "Calves": [("front", "calves"), ("back", "calves")],
    "Tibialis anterior": [("front", "tibialis")],
}
NOT_MUSCLE = {"head", "hair", "hands", "feet", "ankles", "knees"}

# Colours from the app's scheme, per theme: the body, then primary/secondary per kind.
THEMES = {
    "light": {
        "body": "#DAE5E3",
        "outline": "#6F7978",
        "muscle": "#BEC9C7",
        "other": "#A9B4B2",
        "strength": ("#008f84", "#8fd6cf"),
        "cardio": ("#257de0", "#a8cdf6"),
    },
    "dark": {
        "body": "#2F3635",
        "outline": "#899392",
        "muscle": "#4A5352",
        "other": "#3A4241",
        "strength": ("#3cc3b6", "#1d6e68"),
        "cardio": ("#5aa2f2", "#24538c"),
    },
}
KINDS = {"strength": "strength", "cardio": "cardio"}  # library type -> figure (mobility: none)


def init(db):
    global _db
    _db = db


# ---------- drawing ----------


def svg(primary, secondary, kind="strength", theme="light"):
    """The front and back figure with these muscles highlighted (library names)."""
    t = THEMES.get(theme, THEMES["light"])
    strong, light = t[KINDS.get(kind, "strength")]
    level, names = {}, {}
    for role, muscles in (("secondary", secondary), ("primary", primary)):  # primary wins
        for m in muscles:
            for region in REGIONS.get(m, []):
                level[region] = role
                names.setdefault(region, []).append(m)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {2 * W} {H}" role="img" '
        f'aria-label="{escape(_label(primary, secondary), {chr(34): "&quot;"})}">',
        "<!-- body figure: react-muscle-highlighter, MIT License, Copyright (c) 2024 My Muscle Contributors -->",
    ]
    for view in ("front", "back"):  # the back view's paths already sit at x 724-1448
        parts.append("<g>")
        parts.append(
            f'<path d="{_SHAPES["outline"][view]}" fill="{t["body"]}" stroke="{t["outline"]}" stroke-width="3"/>'
        )
        for region, paths in _SHAPES[view].items():
            key = (view, region)
            fill = (
                strong
                if level.get(key) == "primary"
                else light
                if level.get(key) == "secondary"
                else t["other"]
                if region in NOT_MUSCLE
                else t["muscle"]
            )
            title = (
                f"<title>{escape(', '.join(sorted(set(names[key]))))} ({level[key]})</title>" if key in level else ""
            )
            parts.append(f'<g fill="{fill}">{title}' + "".join(f'<path d="{d}"/>' for d in paths) + "</g>")
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)


def _label(primary, secondary):
    p = ", ".join(primary) or "none"
    return f"Primary: {p}" + (f"; secondary: {', '.join(secondary)}" if secondary else "")


def _svg_response(request, body, max_age=0):
    etag = '"' + hashlib.sha256(body.encode()).hexdigest()[:16] + '"'
    headers = {"ETag": etag, "Cache-Control": f"public, max-age={max_age}" if max_age else "no-cache"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="image/svg+xml", headers=headers)


# ---------- muscles of exercises, workouts and templates ----------


def _library(conn):
    """{name: exercise} of the whole library."""
    return {e["name"]: e for e in (json.loads(d) for (d,) in conn.execute("SELECT data FROM exercise_library"))}


def _exercise(conn, key):
    found = exercise_library.find(conn, key)
    return found and json.loads(
        conn.execute("SELECT data FROM exercise_library WHERE id = ?", (found[0],)).fetchone()[0]
    )


def muscles(sets, lib):
    """sets: [(exercise, {values}, warmup)]. Per kind (strength/cardio) the primary and secondary
    muscles worked and working sets per muscle, plus the summary numbers: the exercise count
    covers every exercise; sets, reps, volume, heaviest and average only strength exercises
    (working sets), as in the app. Average is volume per rep, so it counts both hands/sides
    like volume does."""
    out = {k: {"primary": [], "secondary": [], "sets": {}} for k in ("strength", "cardio")}
    exercises, unknown = [], []
    n_sets = reps = 0
    volume = 0.0
    heaviest = None
    cardio_tot = {"exercises": [], "sets": 0, "distance_km": 0.0, "minutes": 0.0}
    for name, v, warmup in sets:
        if name not in exercises:
            exercises.append(name)
        e = lib.get(name)
        if not e:
            if name not in unknown:
                unknown.append(name)
            continue
        kind = KINDS.get(e["type"])
        if not kind or warmup:
            continue
        k = out[kind]
        for role in ("primary", "secondary"):
            for m in e[f"{role}_muscles"]:
                s = k["sets"].setdefault(m, {"primary": 0, "secondary": 0})
                s[role] += 1
        if kind == "cardio":
            if name not in cardio_tot["exercises"]:
                cardio_tot["exercises"].append(name)
            cardio_tot["sets"] += 1
            cardio_tot["distance_km"] += (v.get("distanceKM") or 0) + (v.get("distanceM") or 0) / 1000
            cardio_tot["minutes"] += _minutes(v.get("time"))
        if kind == "strength":
            n_sets += 1
            r = v.get("reps") or 0
            w = v.get("weight")
            reps += r
            load = w if w is not None else (v.get("extraWeight") or 0)
            volume += load * r * analytics.volume_factor(name)
            if w is not None:
                heaviest = w if heaviest is None else max(heaviest, w)
    for k in out.values():
        k["primary"] = sorted(m for m, s in k["sets"].items() if s["primary"])
        k["secondary"] = sorted(m for m, s in k["sets"].items() if not s["primary"])
    return {
        "strength": out["strength"],
        "cardio": out["cardio"] if out["cardio"]["sets"] else None,
        "summary": {
            "exercises": len(exercises),
            "sets": n_sets,
            "reps": reps,
            "volume_kg": round(volume, 1),
            "heaviest_kg": heaviest,
            "average_kg": round(volume / reps, 1) if reps else None,
        },
        "cardio_summary": {
            **cardio_tot,
            "distance_km": round(cardio_tot["distance_km"], 2),
            "minutes": round(cardio_tot["minutes"], 1),
        }
        if cardio_tot["sets"]
        else None,
        **({"not_in_library": unknown} if unknown else {}),
    }


def _minutes(t):
    """ "HH:MM:SS" -> minutes (0 if missing or not a time)."""
    try:
        h, m, sec = (int(x) for x in str(t).split(":"))
        return h * 60 + m + sec / 60
    except (TypeError, ValueError):
        return 0


def _workout_sets(conn, key):
    col = "start" if key.isdigit() else "client_id"
    row = conn.execute(f"SELECT start FROM workouts WHERE {col} = ?", (int(key) if key.isdigit() else key,)).fetchone()
    if not row:
        return None, None
    entries = [
        json.loads(d) for (d,) in conn.execute("SELECT data FROM sets WHERE workout_start = ? ORDER BY idx", (row[0],))
    ]
    return row[0], [(e["exercise"], e, bool(e.get("warmup"))) for e in entries]


def _template_sets(conn, tid):
    row = conn.execute("SELECT data, rev FROM templates WHERE id = ? AND deleted = 0", (tid,)).fetchone()
    if not row:
        return None, None
    t = json.loads(row[0])
    return row[1], [
        (x["exercise"], s, bool(s.get("warmup"))) for b in t["blocks"] for x in b["exercises"] for s in x["sets"]
    ]


def _period_sets(conn, start, end):
    """Working and warm-up sets of the workouts that started on start..end (local dates, inclusive),
    and how many workouts that is."""
    lo = int(datetime.combine(start, datetime.min.time()).timestamp() * 1000)
    hi = int(datetime.combine(end + timedelta(days=1), datetime.min.time()).timestamp() * 1000)
    starts = [s for (s,) in conn.execute("SELECT start FROM workouts WHERE start >= ? AND start < ?", (lo, hi))]
    entries = [
        json.loads(d)
        for (d,) in conn.execute(
            "SELECT data FROM sets WHERE workout_start >= ? AND workout_start < ? ORDER BY workout_start, idx", (lo, hi)
        )
    ]
    return len(starts), [(e["exercise"], e, bool(e.get("warmup"))) for e in entries]


def _with_urls(res, base, version, conn=None):
    """Adds the figure URLs; version (with the library's, so an edited exercise's muscles show)
    lets the browser keep a figure for a month."""
    if conn is not None:
        version = f"{version}.{_library_rev(conn)}"
    v = f"&v={version}"
    res["body"] = {
        "strength": f"{base}/body.svg?kind=strength{v}",
        "cardio": f"{base}/body.svg?kind=cardio{v}" if res["cardio"] else None,
    }
    return res


def _library_rev(conn):
    """Changes when an exercise changes."""
    row = conn.execute(
        "SELECT max(changed_at), count(*), (SELECT max(updated_at) || count(*) FROM exercise_edits) "
        "FROM exercise_library"
    ).fetchone()
    return hashlib.sha256(repr(row).encode()).hexdigest()[:6]


# ---------- endpoints ----------

Theme = Literal["light", "dark"]
Kind = Literal["strength", "cardio"]


@router.get("/body.svg")
def body_svg(request: Request, primary: str = "", secondary: str = "", kind: Kind = "strength", theme: Theme = "light"):
    """The figure for any muscles (comma-separated library names, e.g. primary=Chest,Triceps)."""
    split = lambda s: [m.strip() for m in s.split(",") if m.strip()]
    return _svg_response(request, svg(split(primary), split(secondary), kind, theme), max_age=86400)


@router.get("/body/muscles")
def body_muscles():
    """The muscles the figure knows (the exercise library's) and the regions each is drawn on."""
    return {
        "muscles": {m: [f"{v}:{r}" for v, r in regions] for m, regions in REGIONS.items()},
        "license": "Figure: react-muscle-highlighter, MIT License, Copyright (c) 2024 My Muscle Contributors",
    }


@router.get("/exercises/{key:path}/body.svg")
def exercise_body(request: Request, key: str, theme: Theme = "light", v: Optional[str] = None):
    """An exercise's figure: primary muscles strong, secondary light (teal; blue for cardio).
    Muscles can be edited: kept a day by the browser only with v (any value that changes with them)."""
    with closing(_db()) as conn:
        e = _exercise(conn, key)
    if not e:
        return JSONResponse({"error": "no such exercise"}, status_code=404)
    kind = "cardio" if e["type"] == "cardio" else "strength"
    return _svg_response(
        request, svg(e["primary_muscles"], e["secondary_muscles"], kind, theme), max_age=86400 if v else 0
    )


@router.get("/workouts/{key}/muscles")
def workout_muscles(key: str):
    """Muscles worked in a logged workout (by start or client_id), per kind, and its summary."""
    with closing(_db()) as conn:
        start, sets = _workout_sets(conn, key)
        if sets is None:
            return JSONResponse({"error": "no such workout"}, status_code=404)
        res = muscles(sets, _library(conn))
        return _with_urls(res, f"/workouts/{start}", hashlib.sha256(json.dumps(sets).encode()).hexdigest()[:8], conn)


@router.get("/workouts/{key}/body.svg")
def workout_body(request: Request, key: str, kind: Kind = "strength", theme: Theme = "light", v: Optional[str] = None):
    """A workout's figure for one kind: muscles worked as primary strong, only as secondary light."""
    with closing(_db()) as conn:
        _, sets = _workout_sets(conn, key)
        if sets is None:
            return JSONResponse({"error": "no such workout"}, status_code=404)
        k = muscles(sets, _library(conn))[kind] or {"primary": [], "secondary": []}
    return _svg_response(request, svg(k["primary"], k["secondary"], kind, theme), max_age=86400 * 30 if v else 0)


@router.get("/body/period")
def period_muscles(start_date: date, end_date: date):
    """Muscles worked in all workouts that started from start_date to end_date (inclusive), per
    kind, the summary as for a workout, and figure URLs (/body.svg with the muscle lists)."""
    if start_date > end_date:
        return JSONResponse({"error": "start_date is after end_date"}, status_code=400)
    with closing(_db()) as conn:
        n, sets = _period_sets(conn, start_date, end_date)
        res = muscles(sets, _library(conn))

    def url(kind):
        k = res[kind]
        return "/body.svg?" + urlencode(
            {"primary": ",".join(k["primary"]), "secondary": ",".join(k["secondary"]), "kind": kind}
        )

    res["body"] = {"strength": url("strength"), "cardio": url("cardio") if res["cardio"] else None}
    return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(), "workouts": n, **res}


@router.get("/templates/{tid}/muscles")
def template_muscles(tid: str):
    """Muscles a template works (planned sets), per kind, and its summary."""
    with closing(_db()) as conn:
        rev, sets = _template_sets(conn, tid)
        if sets is None:
            return JSONResponse({"error": "no such template"}, status_code=404)
        res = muscles(sets, _library(conn))
        return _with_urls(res, f"/templates/{quote(tid)}", rev, conn)


@router.get("/templates/{tid}/body.svg")
def template_body(request: Request, tid: str, kind: Kind = "strength", theme: Theme = "light", v: Optional[str] = None):
    with closing(_db()) as conn:
        _, sets = _template_sets(conn, tid)
        if sets is None:
            return JSONResponse({"error": "no such template"}, status_code=404)
        k = muscles(sets, _library(conn))[kind] or {"primary": [], "secondary": []}
    return _svg_response(request, svg(k["primary"], k["secondary"], kind, theme), max_age=86400 * 30 if v else 0)
