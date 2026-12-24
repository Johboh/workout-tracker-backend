"""'I feel lucky': a workout generated from the training history. A row on the rowing machine
(2 km or more), then a few strength exercises for the muscles that need it: those that have waited
longest or had the least work in the last 30 workouts (how long ago an exercise itself was done does
not matter), spread over different muscles, and as familiar as the user asks for. Sets: last
time's, slightly more when the last session went well (double progression); for a new exercise,
a weight guessed from similar exercises the user does. Nothing is stored: every call builds one, in the template
shape, so the app can start it like one of "My workouts".

Picks are greedy: the best exercise first, then the muscles it works count as covered and the
rest are scored again, so two exercises for the same muscles are unlikely. Without a seed the
result is the best combination (the same until the history or the parameters change); with a seed
it picks among the near-best, weighted towards the best, for Shuffle / Replace.
"""

import json
import math
import random
import time
from contextlib import closing
from datetime import datetime
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import appsync
import exercise_library

router = APIRouter()
_db = None

ROWING = "Rowing (Machine)"
NAME = "I feel lucky"
DAY = 86400000

# How much a muscle counts when deciding what is needed: small helpers and muscles hardly anyone
# trains directly would otherwise always look "neglected".
MINOR = {
    "Neck": 0.2,
    "Rotator Cuff": 0.4,
    "Hip flexor": 0.4,
    "Abductors": 0.5,
    "Forearm Flexors": 0.4,
    "Forearm Extensors": 0.3,
    "Tibialis anterior": 0.3,
    "Calves": 0.7,
}
# Equipment new exercises may use: only kinds the user has logged (in the window), never "other"
# (sleds, sandbags, rings...: too likely not at hand).
NEW_EQUIPMENT = {"bodyweight", "barbell", "dumbbell", "kettlebell", "cable", "machine", "band"}
REGULAR = 0.85  # familiarity from which an exercise counts as one of the user's regulars
ROW_KM = {2: ("hard", 1.0), 3: ("brisk", 0.65), 4: ("steady", 0.55), 5: ("steady", 0.9), 6: ("long", 0.35)}


def init(db):
    global _db
    _db = db


class LuckyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    familiarity: int = Field(70, ge=0, le=100)  # share of regulars: 100 all, 0 none (all new or rarely done)
    count: int = Field(4, ge=1, le=8)  # strength exercises after the row
    keep: list[str] = []  # exercises to keep (Replace: the others); they come first
    exclude: list[str] = []  # never pick these (Replace: the one replaced, and earlier ones)
    avoid: list[str] = []  # pick these only if clearly best (Shuffle: the current ones)
    rowing: bool = True
    rowing_km: Optional[float] = Field(None, ge=0.5, le=42)  # keep this distance; null: choose one
    avoid_rowing_km: list[float] = []  # Replace on the row: not these distances
    seed: Optional[int] = None  # null: the best combination; a number: a near-best variation
    workouts: int = Field(30, ge=5, le=300)  # history window: the last this many workouts (breaks don't shrink it)


def _todays_names(conn, req):
    """The request with exercises that an older app names as they were called before."""
    name, new = exercise_library.current(conn), {}
    for k in ("exercise", "workout", "keep", "exclude", "avoid"):
        v = getattr(req, k, None)
        if v:
            new[k] = name(v) if isinstance(v, str) else [name(n) for n in v]
    return req.model_copy(update=new)


def _now_ms():
    return int(time.time() * 1000)


def _load(conn, n_workouts):
    lib = {}
    for (d,) in conn.execute("SELECT data FROM exercise_library"):
        e = json.loads(d)
        lib[e["name"]] = e
    starts = [s for (s,) in conn.execute("SELECT start FROM workouts ORDER BY start DESC LIMIT ?", (n_workouts,))]
    since = min(starts) if starts else _now_ms()
    hist = {}  # exercise -> {"last": ms, "sessions": n, "recent": n in window}
    work = []  # (start, exercise, entry) of working sets in the window
    by_session = {}  # exercise -> {start: entries}
    for start, d in conn.execute("SELECT workout_start, data FROM sets ORDER BY workout_start, idx"):
        e = json.loads(d)
        name = e["exercise"]
        h = hist.setdefault(name, {"last": 0, "sessions": set(), "recent": set()})
        h["sessions"].add(start)
        if start >= since:
            h["recent"].add(start)
            if not e.get("warmup"):
                work.append((start, name, e))
        h["last"] = max(h["last"], start)
        by_session.setdefault(name, {}).setdefault(start, []).append(e)
    for h in hist.values():
        h["sessions"], h["recent"] = len(h["sessions"]), len(h["recent"])
    # exercise -> its last 3 sessions, newest first: [(start, entries)]
    sessions = {n: sorted(d.items(), reverse=True)[:3] for n, d in by_session.items()}
    return lib, hist, work, sessions, sorted(starts)


def _muscle_need(lib, work, now, starts, recovery=True):
    """Per muscle, 0..1: how much it is due, from strength work in the window: how many workouts
    since it was last trained (so a break doesn't make everything look due) and how little work it
    got. Recovery is about time: a muscle trained in the last 2-3 days is held back (unless
    recovery is false: planning a workout for some other day)."""
    vol, last, psets = {}, {}, {}
    for start, name, _ in work:
        e = lib.get(name)
        if not e or e["type"] != "strength":
            continue
        for m in e["primary_muscles"]:
            vol[m] = vol.get(m, 0) + 1
            psets[m] = psets.get(m, 0) + 1
            last[m] = max(last.get(m, 0), start)
        for m in e["secondary_muscles"]:
            vol[m] = vol.get(m, 0) + 0.5
    muscles = {m for e in lib.values() for m in e["primary_muscles"] + e["secondary_muscles"]}
    top = max(vol.values(), default=1)
    need, info = {}, {}
    for m in muscles:
        days = (now - last[m]) / DAY if m in last else None
        since = sum(1 for x in starts if x > last[m]) if m in last else None
        wait = min(since, 8) / 8 if since is not None else 1.0
        n = 0.55 * wait + 0.45 * (1 - min(vol.get(m, 0), top) / top)
        if not recovery:
            pass
        elif days is not None and days < 2:
            n *= 0.3  # trained yesterday or today: let it recover
        elif days is not None and days < 3:
            n *= 0.65
        need[m] = n * MINOR.get(m, 1.0)
        info[m] = {"days": days, "workouts": since, "sets": psets.get(m, 0), "need": need[m]}
    return need, info


def _familiarity(name, hist):
    """0..1: 1 = a regular in the window, 0 = never done."""
    h = hist.get(name)
    if not h:
        return 0.0
    if h["recent"]:
        return 1.0 if h["sessions"] >= 3 else 0.85
    return 0.6 if h["sessions"] >= 3 else 0.4


def _candidates(lib, hist, work, keep, exclude):
    used_eq = {lib[n].get("equipment") for _, n, _ in work if n in lib}
    out = []
    for name, e in lib.items():
        if e["type"] != "strength" or not e["suggest"]:
            continue
        if name in keep or name in exclude:
            continue
        if name not in hist and (e.get("equipment") not in NEW_EQUIPMENT or e.get("equipment") not in used_eq):
            continue
        if not e["primary_muscles"]:
            continue
        out.append(name)
    return out


def _score(e, need, fam, sessions, target, taken):
    """How well an exercise fits now. need: per muscle (what drives the choice); fam: _familiarity;
    sessions: times done (a slight nudge to what the user knows); target: the slider 0..1 (among
    the non-regulars: 1 favours done-before, 0 new); taken: primary muscles already picked."""
    prim = [need.get(m, 0) for m in e["primary_muscles"]]
    sec = [need.get(m, 0) for m in e["secondary_muscles"]]
    n = 0.75 * max(prim) + 0.25 * (sum(prim) / len(prim)) + (0.15 * sum(sec) / len(sec) if sec else 0)
    pref = 1.0 if fam >= REGULAR else target * fam + (1 - target) * (1 - fam)
    overlap = 0.5 ** len(set(e["primary_muscles"]) & taken)
    return n * pref * overlap * (1 + 0.05 * min(sessions, 10) / 10)


STEP = {"barbell": 2.5, "cable": 2.5, "machine": 2.5}
KETTLEBELLS = [4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 32, 36, 40, 44, 48]
REP_TOP, REP_RESET = 12, 10  # double progression: add reps up to 12, then weight and back to 10
# Weight of one implement per equipment change (per hand for dumbbells/kettlebells, as logged).
CONVERT = {
    ("barbell", "dumbbell"): 0.4,
    ("dumbbell", "barbell"): 2.2,
    ("kettlebell", "dumbbell"): 1.0,
    ("dumbbell", "kettlebell"): 1.0,
    ("barbell", "kettlebell"): 0.4,
    ("kettlebell", "barbell"): 2.2,
}


def _round(w, eq, up=False):
    """A weight the equipment has: kettlebell sizes, 2.5 kg for bars and stacks, else 0.5 kg."""
    if eq == "kettlebell":
        sizes = [k for k in KETTLEBELLS if (k >= w if up else k <= w)]
        return (min(sizes) if up else max(sizes)) if sizes else (KETTLEBELLS[-1] if up else None)
    step = 2.5 if eq in STEP else 0.5
    r = (math.ceil if up else math.floor)(w / step + (-1e-9 if up else 1e-9)) * step
    return r if r > 0 else None


def _heavier(w, eq):
    """A small step up: the next kettlebell, 2.5 kg on a bar or stack, about 5 % (≥1 kg) otherwise."""
    if eq == "kettlebell":
        return _round(w + 0.01, eq, up=True)
    if eq in STEP:
        return w + STEP[eq]
    return w + max(1.0, math.ceil(w * 0.05 / 0.5) * 0.5)


def _straight(entries):
    """A session's entries -> straight sets (warm-ups kept); circuit/EMOM rounds as at most 3 sets."""
    special = any(x.get("specialset") for x in entries)
    sets = appsync.entries_to_blocks([{**x, "specialset": None} for x in entries])[0]["exercises"][0]["sets"]
    if special:
        sets = [x for x in sets if not x.get("warmup")][:3]
        sets += [dict(sets[-1]) for _ in range(3 - len(sets))]
    return sets


def _e1rm(ss):
    """Best Epley estimate (weight x (1 + reps/30), sets of 1-15 reps) over sessions, and that set."""
    best = None
    for _, entries in ss:
        for x in entries:
            w, r = x.get("weight"), x.get("reps")
            if x.get("warmup") or not w or not r or r > 15:
                continue
            v = w * (1 + r / 30)
            if not best or v > best[0]:
                best = (v, w, r)
    return best


def _progress(name, e, ss, now):
    """Last time's sets, a little more if the last session went well and was recent."""
    start, entries = ss[0]
    sets = _straight(entries)
    work = [x for x in sets if not x.get("warmup")]
    days = (now - start) / DAY
    eq = e.get("equipment")
    if days > 60:
        eased = False
        for x in sets:
            for k in ("weight", "extraWeight"):
                if x.get(k):
                    x[k] = _round(x[k] * 0.9, eq) or x[k]
                    eased = True
        return sets, (
            f"About 10 % lighter than last time: {int(days)} days ago"
            if eased
            else f"As last time ({int(days)} days ago): take it easy"
        )
    if days > 30:  # a month or more away from it: hold, don't push
        return sets, f"As last time ({_ago(days)})"
    if any(x.get("fail") for x in work):
        return sets, "As last time: you went to failure then"
    reps = [x.get("reps") for x in work]
    if any(r is None for r in reps) and any(x.get("time") for x in work):  # timed
        for x in work:
            t = sum(int(a) * b for a, b in zip(x["time"].split(":"), (3600, 60, 1))) + 5
            x["time"] = f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"
        return sets, "+5 s per set: all done last time"
    if not reps or any(r is None for r in reps) or any(x.get("max") for x in work):
        return sets, "As last time"
    if any(r < reps[0] for r in reps[1:]):
        return sets, "As last time: reps dropped over the sets"
    if all(x.get("weight") for x in work) and not any(x.get("distanceM") for x in work):
        heavier = more = False
        for x in work:
            if x["reps"] >= REP_TOP:
                x["weight"], x["reps"] = _heavier(x["weight"], eq), REP_RESET
                heavier = True
            else:
                x["reps"] += 1
                more = True
        if heavier:
            return sets, (
                f"Heavier, {REP_RESET} reps: you reached {REP_TOP} last time"
                + (" (+1 rep on the other sets)" if more else "")
            )
        return sets, "+1 rep per set: all sets done last time"
    if all(x.get("weight") is None for x in work):  # bodyweight (maybe + added)
        for x in work:
            x["reps"] = min(x["reps"] + 1, 30)
        return sets, "+1 rep per set: all sets done last time"
    return sets, "As last time"


def _guess(name, e, lib, sessions):
    """Sets for an exercise the user has not done: weights from a similar one they do."""
    f = set(e.get("fields") or [])
    eq = e.get("equipment")
    if {"weight", "reps"} <= f:
        cands = []
        for n, ss in sessions.items():
            d = lib.get(n)
            if not d or d["type"] != "strength" or not d["primary_muscles"]:
                continue
            best = _e1rm(ss)
            if not best:
                continue
            conv = 1.0 if d.get("equipment") == eq else CONVERT.get((d.get("equipment"), eq))
            if conv is None:
                continue
            if n in e.get("similar", []) or name in d.get("similar", []):
                prio, factor = 2, 0.9
            elif (
                d["primary_muscles"][0] == e["primary_muscles"][0]
                and len(set(d["primary_muscles"]) ^ set(e["primary_muscles"])) <= 2
            ):
                prio, factor = 1, 0.75
            else:
                continue
            cands.append((prio, len(ss), n, best[0] * conv * factor, best[1], best[2]))
        if cands:
            _, _, src, e1, w0, r0 = max(cands)
            w = _round(e1 / (1 + REP_RESET / 30), eq)
            if w:
                return (
                    [{"weight": w, "reps": REP_RESET} for _ in range(3)],
                    f"Weight guessed from your {src} ({w0:g} kg × {r0}): adjust if it feels off",
                )
        return [
            {"reps": REP_RESET} for _ in range(3)
        ], f"New: pick a weight you can lift {REP_RESET} times with good form"
    if "reps" in f:
        like = [
            max((x.get("reps") or 0) for _, en in sessions[n][:1] for x in en if not x.get("warmup"))
            for n in e.get("similar", [])
            if n in sessions and lib.get(n, {}).get("fields") and "weight" not in lib[n]["fields"]
        ]
        like = [r for r in like if r]
        reps = max(5, round(max(like) * 0.8)) if like else 8
        return [{"reps": reps} for _ in range(3)], (
            "Reps guessed from a similar exercise you do" if like else "New: stop a couple of reps before failure"
        )
    if "time" in f:
        return [{"time": "00:00:30"} for _ in range(3)], "New: 30 s to start"
    if "distanceM" in f:
        return [{"distanceM": 30} for _ in range(3)], "New: pick a weight you can carry 30 m"
    return [{"reps": REP_RESET} for _ in range(3)], "New"


def _plan(name, e, lib, sessions, now):
    """(planned sets, how they were set)."""
    if name in sessions:
        return _progress(name, e, sessions[name], now)
    return _guess(name, e, lib, sessions)


def _ago(days):
    if days is None:
        return None
    d = int(days)
    return "today" if d == 0 else "yesterday" if d == 1 else f"{d} days ago"


def _reason(name, e, hist, minfo, now, window):
    """Why it was picked: the muscle that needed it most, then how well the user knows it."""
    m = max(e["primary_muscles"], key=lambda x: minfo.get(x, {}).get("need", 0))
    i = minfo.get(m, {})
    d = i.get("days")
    w = i.get("workouts")
    if d is None:
        why = f"{m}: not trained in your last {window} workouts"
    elif d >= 4:
        why = f"{m} last trained {_ago(d)}" + (f", {w} workouts ago" if w and w >= 2 else "")
    else:
        why = f"{m}: {i.get('sets', 0)} sets in your last {window} workouts"
    h = hist.get(name)
    if d is not None and d < 4 and not (h and h["recent"]):
        why = "For variety"  # a non-regular slot, not a neglected muscle
    if not h:
        why += " · new for you"
    elif not h["recent"]:
        why += f" · you last did it {_ago((now - h['last']) / DAY)}"
    return why


def _rowing(lib, work, req, rng):
    """The row: (distance km, planned set, reason), or None."""
    rows = [(s, e) for s, n, e in work if n == ROWING and (e.get("distanceKM") or e.get("distanceM"))]
    km_of = lambda e: (e.get("distanceKM") or 0) + (e.get("distanceM") or 0) / 1000
    recent = [round(km_of(e)) for _, e in sorted(rows, key=lambda r: -r[0])[:3]]
    if req.rowing_km:
        km = req.rowing_km
        why = "Kept"
    else:
        options = []
        for k, (_, base) in ROW_KM.items():
            if k in req.avoid_rowing_km:
                continue
            w = base * (0.45 if recent and recent[0] == k else 0.75 if k in recent else 1.0)
            options.append((w, k))
        if not options:
            options = [(1, 2)]
        options.sort(reverse=True)
        km = options[0][1] if rng is None else _weighted(rng, [(k, w) for w, k in options[:4]])
        feel = ROW_KM.get(km, ("steady",))[0]
        why = f"{km:g} km {feel}" + (
            f": your last rows were {', '.join(f'{r:g}' for r in recent)} km" if recent else ""
        )
    # target: the latest time at this distance, else an estimate from the latest row (Riegel)
    same = [(s, e) for s, e in rows if abs(km_of(e) - km) < 0.01 and e.get("time")]
    secs = lambda t: sum(int(x) * f for x, f in zip(t.split(":"), (3600, 60, 1)))
    hms = lambda s: f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}:{int(round(s % 60)):02d}"
    st = {"distanceKM": km}
    if same:
        t = max(same, key=lambda r: r[0])[1]["time"]
        st["time"] = t
        st["comment"] = f"Last time {t.lstrip('0:') or '0'} at {km:g} km"
    elif any(e.get("time") for _, e in rows):
        s0, e0 = max(((s, e) for s, e in rows if e.get("time")), key=lambda r: r[0])
        if km_of(e0):
            est = secs(e0["time"]) * (km / km_of(e0)) ** 1.06
            est = round(est / 5) * 5
            st["time"] = hms(est)
            st["comment"] = f"Estimated from your {km_of(e0):g} km on {datetime.fromtimestamp(s0 / 1000):%-d %b}"
    return km, st, why


def _weighted(rng, items):
    total = sum(w for _, w in items)
    x = rng.random() * total
    for v, w in items:
        x -= w
        if x <= 0:
            return v
    return items[-1][0]


def generate(conn, req: LuckyRequest):
    now = _now_ms()
    lib, hist, work, sessions, starts = _load(conn, req.workouts)
    need, minfo = _muscle_need(lib, work, now, starts)
    rng = random.Random(req.seed) if req.seed is not None else None
    target = req.familiarity / 100
    keep = [n for n in req.keep if n in lib and n != ROWING]
    unknown = [n for n in req.keep if n not in lib]

    def cover(e):
        for m in e["primary_muscles"]:
            need[m] = need.get(m, 0) * 0.2
        for m in e["secondary_muscles"]:
            need[m] = need.get(m, 0) * 0.65

    for n in keep:
        cover(lib[n])
    cands = _candidates(lib, hist, work, set(keep), set(req.exclude))
    # The slider decides how many picks are "fresh" (new, or not done in the window) rather than
    # regulars: round(count * (1 - familiarity)). Kept exercises count towards their kind.
    fresh_slots = round(req.count * (1 - target))
    regular_slots = req.count - fresh_slots
    for n in keep:
        if _familiarity(n, hist) >= REGULAR:
            regular_slots -= 1
        else:
            fresh_slots -= 1
    similar_block = {s for n in keep for s in lib[n].get("similar", [])}
    taken = {m for n in keep for m in lib[n]["primary_muscles"]}
    picks = []
    while len(keep) + len(picks) < req.count and cands:
        scored = []
        for n in cands:
            if n in similar_block:
                continue
            regular = _familiarity(n, hist) >= REGULAR
            if (regular and regular_slots <= 0 and fresh_slots > 0) or (
                not regular and fresh_slots <= 0 and regular_slots > 0
            ):
                continue
            e = lib[n]
            h = hist.get(n)
            s = _score(e, need, _familiarity(n, hist), h["sessions"] if h else 0, target, taken)
            if n in req.avoid:
                s *= 0.35
            scored.append((s, n))
        if not scored:
            break
        scored.sort(reverse=True)
        if rng is None:
            name = scored[0][1]
        else:  # near-best only, weighted strongly to the best
            best = scored[0][0]
            pool = [(n, (s / best) ** 4) for s, n in scored[:8] if best and s >= 0.6 * best]
            name = _weighted(rng, pool or [(scored[0][1], 1)])
        picks.append(name)
        cands.remove(name)
        if _familiarity(name, hist) >= REGULAR:
            regular_slots -= 1
        else:
            fresh_slots -= 1
        similar_block |= set(lib[name].get("similar", []))
        taken |= set(lib[name]["primary_muscles"])
        cover(lib[name])

    # big compound lifts first, then smaller ones (kept ones stay where the client has them)
    picks.sort(key=lambda n: -(len(lib[n]["primary_muscles"]) + 0.5 * len(lib[n]["secondary_muscles"])))
    blocks, out_picks = [], []
    row = None
    if req.rowing and ROWING in lib:
        km, st, why = _rowing(lib, work, req, rng)
        blocks.append({"type": "exercise", "exercises": [{"exercise": ROWING, "sets": [st]}]})
        row = {"exercise": ROWING, "distance_km": km, "reason": why}
    primary, secondary = [], []
    for n in keep + picks:
        e = lib[n]
        sets, plan = _plan(n, e, lib, sessions, now)
        blocks.append({"type": "exercise", "exercises": [{"exercise": n, "sets": sets}]})
        h = hist.get(n)
        out_picks.append(
            {
                "exercise": n,
                "kept": n in keep,
                "reason": _reason(n, e, hist, minfo, now, req.workouts),
                "plan": plan,
                "familiar": "regular" if h and h["recent"] else "done_before" if h else "new",
                "last_done": appsync._iso(h["last"]) if h else None,
                "primary_muscles": e["primary_muscles"],
                "secondary_muscles": e["secondary_muscles"],
            }
        )
        primary += [m for m in e["primary_muscles"] if m not in primary]
        secondary += [m for m in e["secondary_muscles"] if m not in secondary]
    secondary = [m for m in secondary if m not in primary]
    t = appsync.Template(
        name=NAME,
        blocks=blocks,
        fixed=True,
        note=f"Generated {datetime.now():%-d %b %Y} from your last {req.workouts} workouts.",
    )
    res = {
        **t.model_dump(exclude_none=True, exclude={"base_rev"}),
        "rowing": row,
        "picks": out_picks,
        "muscles": {
            "primary": sorted(primary),
            "secondary": sorted(secondary),
            "body": "/body.svg?"
            + urlencode(
                {"primary": ",".join(sorted(primary)), "secondary": ",".join(sorted(secondary)), "kind": "strength"}
            ),
        },
        "params": req.model_dump(),
    }
    if len(keep) + len(picks) < req.count:
        res["short"] = "Not enough exercises fit; lower the familiarity or exclude fewer."
    if unknown:
        res["unknown"] = unknown
    return res


@router.post("/lucky")
def lucky_post(req: LuckyRequest):
    """Generate an 'I feel lucky' workout (see the request fields)."""
    with closing(_db()) as conn:
        return generate(conn, _todays_names(conn, req))


@router.get("/lucky")
def lucky_get(familiarity: int = 70, count: int = 4, seed: Optional[int] = None, rowing: bool = True):
    """The same with defaults, for a quick look: the best combination unless a seed is given."""
    try:
        req = LuckyRequest(familiarity=familiarity, count=count, seed=seed, rowing=rowing)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=422)
    with closing(_db()) as conn:
        return generate(conn, _todays_names(conn, req))


# ---------- Swap exercise (in an active workout) ----------


class SwapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    exercise: str = Field(min_length=1)  # the exercise to swap out
    template_id: Optional[str] = None  # the workout's template, if it was started from one
    workout: list[str] = []  # the other exercises in the active workout (never offered)
    exclude: list[str] = []  # never offer these ("Show others": the ones shown so far)
    count: int = Field(3, ge=1, le=8)
    familiarity: int = Field(80, ge=0, le=100)  # 100: prefer what you know; 0: prefer new ones
    sets: Optional[int] = Field(None, ge=1, le=20)  # working sets to plan; default: as in the template
    skip_recent: bool = True  # not exercises done today or yesterday (false: editing a template)
    workouts: int = Field(30, ge=5, le=300)


RECENT_DAYS = 2  # an exercise done on one of the last this many days (today included) is not offered
ROTATION_MIN = 2  # a template done this many times in the window is part of the rotation


def _rotation(conn, n_workouts, current):
    """Templates the user does regularly (at least ROTATION_MIN times in the window), other than
    the current one: their exercises would otherwise come up again within days. A workout counts
    for a template by its template_id, or (an imported one) by the same name."""
    tpls = {
        tid: (name, json.loads(d))
        for tid, name, d in conn.execute("SELECT id, name, data FROM templates WHERE deleted = 0")
    }
    cur_name = tpls[current][0] if current in tpls else None
    done = conn.execute("SELECT name, template_id FROM workouts ORDER BY start DESC LIMIT ?", (n_workouts,)).fetchall()
    out = {}
    for tid, (name, data) in tpls.items():
        if tid == current or name == cur_name:
            continue
        n = sum(1 for wn, wt in done if wt == tid or (not wt and wn == name))
        if n >= ROTATION_MIN:
            for b in data["blocks"]:
                for x in b["exercises"]:
                    out.setdefault(x["exercise"], name)
    return out, tpls.get(current)


def _sets_in(template, name):
    if not template:
        return None
    for b in template[1]["blocks"]:
        for x in b["exercises"]:
            if x["exercise"] == name:
                return len([s for s in x["sets"] if not s.get("warmup")]) or None
    return None


def _recent(lib, hist):
    """Exercises done on one of the last RECENT_DAYS days."""
    today = datetime.now().date()
    return sorted(
        n
        for n, h in hist.items()
        if n in lib and h["last"] and (today - datetime.fromtimestamp(h["last"] / 1000).date()).days < RECENT_DAYS
    )


def _join(ms):
    ms = [x.lower() for x in ms[:3]]
    return ms[0] if len(ms) == 1 else ", ".join(ms[:-1]) + " and " + ms[-1]


def swap(conn, req: SwapRequest):
    now = _now_ms()
    lib, hist, work, sessions, starts = _load(conn, req.workouts)
    orig = lib.get(req.exercise)
    if not orig:
        return None
    rotation, template = _rotation(conn, req.workouts, req.template_id)
    n_sets = req.sets or _sets_in(template, req.exercise)
    if not n_sets and req.exercise in sessions:
        n_sets = len([x for x in _straight(sessions[req.exercise][0][1]) if not x.get("warmup")])
    n_sets = n_sets or 3
    target = req.familiarity / 100
    used_eq = {lib[n].get("equipment") for _, n, _ in work if n in lib}
    blocked = {req.exercise, *req.workout, *req.exclude}
    recent = _recent(lib, hist) if req.skip_recent else []
    P, S = set(orig["primary_muscles"]), set(orig["secondary_muscles"])
    main_first = orig["primary_muscles"][0] if orig["primary_muscles"] else None
    scored, fallback = [], []
    for name, e in lib.items():
        if name in blocked or name in recent or not e["suggest"]:
            continue
        if e["type"] != orig["type"]:
            continue
        if name not in hist and (e.get("equipment") not in NEW_EQUIPMENT or e.get("equipment") not in used_eq):
            continue
        p, s = set(e["primary_muscles"]), set(e["secondary_muscles"])
        if P and not P & p:
            continue  # must work the same main muscles
        similar = name in orig.get("similar", []) or req.exercise in e.get("similar", [])
        m = (
            (0.6 * len(P & p) / len(P | p) if P else 0.3)
            + 0.25 * (len((P | S) & (p | s)) / len(P | S | p | s) if P | S | p | s else 0)
            + (0.2 if main_first and e["primary_muscles"][:1] == [main_first] else 0)
            + (0.3 if similar else 0)
        )
        fam = _familiarity(name, hist)
        h = hist.get(name)
        pref = target * fam + (1 - target) * (1 - fam)
        score = m * (0.15 + 0.85 * pref) * (1 + 0.05 * min(h["sessions"] if h else 0, 10) / 10)
        (fallback if name in rotation else scored).append([score, name])

    def pick(pool, k):
        out = []
        pool = [list(x) for x in pool]
        while pool and len(out) < k:
            pool.sort(reverse=True)
            s, name = pool.pop(0)
            out.append(name)
            e = lib[name]
            for x in pool:  # spread the options: not three of the same kind
                d = lib[x[1]]
                if x[1] in e.get("similar", []) or name in d.get("similar", []):
                    x[0] *= 0.7
                if d.get("equipment") == e.get("equipment"):
                    x[0] *= 0.85
        return out

    names = pick(scored, req.count)
    names += pick(fallback, req.count - len(names))
    options = []
    for name in names:
        e = lib[name]
        sets, plan = _plan(name, e, lib, sessions, now)
        warm = [x for x in sets if x.get("warmup")]
        workset = appsync._resize([x for x in sets if not x.get("warmup")], n_sets)
        h = hist.get(name)
        shared = [m for m in orig["primary_muscles"] if m in e["primary_muscles"]]
        if shared:
            ms = _join(shared)
            why = f"{ms[0].upper()}{ms[1:]}, like {req.exercise}"
        else:
            why = f"Instead of {req.exercise}"
        if name in orig.get("similar", []) or req.exercise in e.get("similar", []):
            why += " · a close variation"
        if not h:
            why += " · new for you"
        else:
            why += f" · you last did it {_ago((now - h['last']) / DAY)}"
        if name in rotation:
            why += f" · also in {rotation[name]}: nothing else fits"
        options.append(
            {
                "exercise": name,
                "reason": why,
                "plan": plan,
                "sets": warm + workset,
                "familiar": "regular" if h and h["recent"] else "done_before" if h else "new",
                "last_done": appsync._iso(h["last"]) if h else None,
                "also_in": rotation.get(name),
                "primary_muscles": e["primary_muscles"],
                "secondary_muscles": e["secondary_muscles"],
            }
        )
    res = {
        "exercise": req.exercise,
        "options": options,
        "avoided": {"workouts": sorted(set(rotation.values())), "recent": recent},
        "params": req.model_dump(),
    }
    if len(options) < req.count:
        res["short"] = (
            "Not many exercises fit: these are all there are."
            if options
            else "Nothing fits: no other exercise works the same muscles."
        )
    return res


@router.post("/swap")
def swap_post(req: SwapRequest):
    """Suggestions to swap one exercise in an active workout (see the request fields). Nothing is
    stored: the app logs the one picked, and tells the server with `swaps` when it uploads."""
    with closing(_db()) as conn:
        res = swap(conn, _todays_names(conn, req))
    if res is None:
        return JSONResponse({"error": f"unknown exercise: {req.exercise}"}, status_code=404)
    return res


# ---------- Suggest exercises to add (a workout or a template being put together) ----------


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workout: list[str] = []  # what the workout has: its muscles count as covered; never offered
    template_id: Optional[str] = None  # the template, if editing one or doing one
    exclude: list[str] = []  # never offer these ("Show others": the ones shown so far)
    count: int = Field(3, ge=1, le=8)
    familiarity: int = Field(80, ge=0, le=100)  # 100: prefer what you know; 0: prefer new ones
    skip_recent: bool = True  # a workout being done: nothing done today or yesterday, and
    # muscles trained then rest; false: a template for some other day
    workouts: int = Field(30, ge=5, le=300)


def suggest(conn, req: SuggestRequest):
    """Strength exercises that fit the workout: they work the muscles its strength exercises work
    (the main ones most), lean towards muscles that need it (as "I feel lucky" sees it) and are
    spread over different muscles and equipment. An empty workout gets what the muscles need."""
    now = _now_ms()
    lib, hist, work, sessions, starts = _load(conn, req.workouts)
    need, minfo = _muscle_need(lib, work, now, starts, recovery=req.skip_recent)
    rotation, _ = _rotation(conn, req.workouts, req.template_id)
    target = req.familiarity / 100
    have = [lib[n] for n in req.workout if n in lib and lib[n]["type"] == "strength"]
    focus = {}  # muscle -> how much the workout works it
    for e in have:
        for m in e["primary_muscles"]:
            focus[m] = focus.get(m, 0) + 1
        for m in e["secondary_muscles"]:
            focus[m] = focus.get(m, 0) + 0.4
    top = max(focus.values(), default=0)
    focus = {m: v / top for m, v in focus.items()}
    top_need = max(need.values(), default=0) or 1
    shapes = {frozenset(e["primary_muscles"]) for e in have}
    recent = _recent(lib, hist) if req.skip_recent else []
    blocked = set(req.workout) | set(req.exclude) | set(recent)
    blocked |= {s for e in have for s in e.get("similar", [])}  # close variations of what is there
    pool = {}
    for name in _candidates(lib, hist, work, set(), blocked):
        e = lib[name]
        prim, sec = e["primary_muscles"], e["secondary_muscles"]
        if focus:
            fp = [focus.get(m, 0) for m in prim]
            fs = [focus.get(m, 0) for m in sec] or fp
            fit = 0.45 * max(fp) + 0.4 * sum(fp) / len(fp) + 0.15 * sum(fs) / len(fs)
            if fit < 0.25:
                continue  # works other muscles than the workout does
            if frozenset(prim) in shapes:
                fit *= 0.8  # the same main muscles as one already there
        else:
            fit = 1.0
        n = max(need.get(m, 0) for m in prim) / top_need
        fam = _familiarity(name, hist)
        h = hist.get(name)
        pref = target * fam + (1 - target) * (1 - fam)
        pool[name] = fit * (0.5 + 0.5 * n) * (0.15 + 0.85 * pref) * (1 + 0.05 * min(h["sessions"] if h else 0, 10) / 10)

    picks = []
    while len(picks) < req.count and pool:
        regular = {n: v for n, v in pool.items() if n not in rotation}
        name = max(regular or pool, key=lambda n: (regular or pool)[n])
        e = pool.pop(name) and lib[name]
        picks.append(name)
        for x in list(pool):  # spread the options
            d = lib[x]
            if x in e.get("similar", []) or name in d.get("similar", []):
                del pool[x]
                continue
            pool[x] *= 0.6 ** len(set(d["primary_muscles"]) & set(e["primary_muscles"]))
            if d.get("equipment") == e.get("equipment"):
                pool[x] *= 0.85

    options = []
    for name in picks:
        e = lib[name]
        sets, plan = _plan(name, e, lib, sessions, now)
        shared = [m for m in e["primary_muscles"] if focus.get(m, 0) >= 0.5]
        if shared:
            ms = _join(shared)
            why = f"{ms[0].upper()}{ms[1:]}, like the rest of the workout"
        else:
            m = max(e["primary_muscles"], key=lambda x: need.get(x, 0))
            i = minfo.get(m, {})
            why = f"{m}: " + (
                f"not trained in your last {req.workouts} workouts"
                if i.get("days") is None
                else f"last trained {_ago(i['days'])}"
            )
        h = hist.get(name)
        if not h:
            why += " · new for you"
        else:
            why += f" · you last did it {_ago((now - h['last']) / DAY)}"
        if name in rotation:
            why += f" · also in {rotation[name]}: nothing else fits"
        options.append(
            {
                "exercise": name,
                "reason": why,
                "plan": plan,
                "sets": sets,
                "familiar": "regular" if h and h["recent"] else "done_before" if h else "new",
                "last_done": appsync._iso(h["last"]) if h else None,
                "also_in": rotation.get(name),
                "primary_muscles": e["primary_muscles"],
                "secondary_muscles": e["secondary_muscles"],
            }
        )
    res = {
        "options": options,
        "avoided": {"workouts": sorted(set(rotation.values())), "recent": recent},
        "params": req.model_dump(),
    }
    if len(options) < req.count:
        res["short"] = "Not many exercises fit: these are all there are." if options else "Nothing else fits."
    return res


@router.post("/suggest")
def suggest_post(req: SuggestRequest):
    """Exercises to add to a workout or template, for the muscles it doesn't cover yet (see the
    request fields). Nothing is stored."""
    with closing(_db()) as conn:
        return suggest(conn, _todays_names(conn, req))
