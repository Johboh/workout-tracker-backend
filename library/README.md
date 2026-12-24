# Exercise library

The exercises every new backend starts with, one JSON file per exercise. The server never changes
these files: edits made in the app or on the web, and exercises people create themselves, are kept
in the server's database.

## A file

`bench-press.json`:

| Field | Required | What |
|---|---|---|
| `id` | yes | The file's name without `.json`: lower case letters, digits and hyphens. **Never changes**, even if the name does. |
| `name` | yes | What the app shows. Unique. If you change it, the server renames the exercise in everyone's history and workouts. |
| `aliases` | | Other common names, for search. |
| `type` | yes | `strength`, `cardio` or `mobility`. |
| `equipment` | yes | `barbell`, `dumbbell`, `kettlebell`, `cable`, `machine`, `bodyweight`, `band`, `other` or `null`. |
| `primary_muscles` | yes | The muscles it trains (or stretches). At least one. |
| `secondary_muscles` | yes | Muscles that help. May be empty. |
| `fields` | yes | What is logged per set: `weight`, `reps`, `extraWeight`, `bodyweight`, `time`, `distanceKM`, `distanceM`, `calories`, `time-per-500`, `rpm`, `heartRate`. In that order. |
| `per_side` | yes | `true`: done one side at a time, and the reps are logged per side. |
| `per_hand` | yes | `true`: one weight in each hand, and the weight is logged per hand. |
| `bar_kg` | | For exercises with plates on both ends of a bar: the usual bar's weight. |
| `setup` | | Settings worth remembering: `incline` (bench), `damper` (rowing machine). |
| `suggest` | | `false`: never picked for a suggested workout. |
| `similar` | yes | Up to 6 ids of exercises that can replace it, the closest first. |
| `steps` | yes | 3 to 6 steps, in plain English. |
| `comment` | yes | What it is good for, and a tip or two. |

Muscle groups (Back, Shoulders …) are not stored: they follow from the primary muscles
(`GROUPS` in `backend/exercise_library.py`).

An exercise whose file is removed stays with those who have used it, as one of their own.

## Adding or changing one

- Write the text yourself. Don't copy it from another app, site or book.
- Names: equipment first ("Barbell Curtsy Lunge"), singular, hyphens in "Close-Grip" and "Single-Leg", no brackets.
- Run `python3 library/check.py`.
