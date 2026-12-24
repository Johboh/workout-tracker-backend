#!/usr/bin/env python3
"""Checks the exercise files here (the format is in README.md). Prints what is wrong, exit code 1."""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
TYPES = {"strength", "cardio", "mobility"}
EQUIPMENT = {"barbell", "dumbbell", "kettlebell", "cable", "machine", "bodyweight", "band", "other", None}
MUSCLES = {
    "Abductors",
    "Abs",
    "Adductors",
    "Biceps",
    "Calves",
    "Chest",
    "Forearm Extensors",
    "Forearm Flexors",
    "Front Deltoids",
    "Glutes",
    "Hamstrings",
    "Hip flexor",
    "Lats",
    "Lower Back",
    "Middle Deltoids",
    "Neck",
    "Obliques",
    "Quads",
    "Rear Deltoids",
    "Rotator Cuff",
    "Tibialis anterior",
    "Trapezius",
    "Triceps",
}
FIELDS = [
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
    "heartRate",
]
SETUP = {"incline", "damper"}
REQUIRED = {
    "id": str,
    "name": str,
    "type": str,
    "equipment": (str, type(None)),
    "primary_muscles": list,
    "secondary_muscles": list,
    "fields": list,
    "per_side": bool,
    "per_hand": bool,
    "similar": list,
    "steps": list,
    "comment": str,
}
OPTIONAL = {"aliases": list, "bar_kg": (int, float), "setup": list, "suggest": bool}


def check(e, stem, ids):
    """What is wrong with one exercise: [text]."""
    known = {**REQUIRED, **OPTIONAL}
    bad = [f"no {k}" for k in REQUIRED if k not in e] + [f"unknown field {k}" for k in e if k not in known]
    bad += [f"{k} has the wrong type" for k, v in e.items() if k in known and not isinstance(v, known[k])]
    if bad:
        return bad
    muscles = e["primary_muscles"] + e["secondary_muscles"]
    rules = {
        "id is not the file's name": e["id"] == stem,
        "id may only have a-z, 0-9 and hyphens": re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", e["id"]),
        "name is empty, or has / or surrounding spaces": e["name"]
        and "/" not in e["name"]
        and e["name"] == e["name"].strip(),
        "unknown type": e["type"] in TYPES,
        "unknown equipment": e["equipment"] in EQUIPMENT,
        "no primary muscle": e["primary_muscles"],
        "unknown muscle": set(muscles) <= MUSCLES,
        "a muscle is listed twice": len(set(muscles)) == len(muscles),
        "fields: none, unknown, twice or in the wrong order": e["fields"]
        and e["fields"] == [f for f in FIELDS if f in e["fields"]],
        "unknown setup": set(e.get("setup", [])) <= SETUP,
        "bar_kg is for barbell exercises": "bar_kg" not in e or e["equipment"] == "barbell",
        "similar: at most 6, each once, not itself": len(e["similar"]) <= 6
        and len(set(e["similar"]) - {e["id"]}) == len(e["similar"]),
        "similar has an unknown id": set(e["similar"]) <= ids,
        "steps: 3 to 6, none empty": 3 <= len(e["steps"]) <= 6
        and all(isinstance(s, str) and s.strip() for s in e["steps"]),
        "comment is empty": e["comment"].strip(),
    }
    return [text for text, ok in rules.items() if not ok]


def main():
    files = sorted(HERE.glob("*.json"))
    ids, names, wrong = {f.stem for f in files}, {}, 0
    for f in files:
        try:
            e = json.loads(f.read_text(encoding="utf-8"))
            bad = check(e, f.stem, ids)
        except (ValueError, AttributeError) as x:
            e, bad = {}, [f"not a JSON object: {x}"]
        for n in [e.get("name"), *(e.get("aliases") or [])] if not bad else []:
            other = names.setdefault(n.lower(), f.name)
            if other != f.name:
                bad.append(f"the name {n} is also in {other}")
        for b in bad:
            print(f"{f.name}: {b}")
        wrong += bool(bad)
    print(f"{len(files)} exercises, {wrong} with something wrong")
    return 1 if wrong or not files else 0


if __name__ == "__main__":
    sys.exit(main())
