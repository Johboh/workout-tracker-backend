# Exercise library

The exercises every new backend starts with, one JSON file per exercise. The server never changes
these files: edits made in the app or on the web page, and exercises people create themselves, are
kept in the server's database.

## Add or change an exercise

1. Copy a file that is much like it, and name the copy after the exercise: `bench-press.json`.
2. Change the fields, as described below.
3. Run `python3 library/check.py`. It names every file with something wrong, and GitHub runs it too.
4. Rebuild the backend to see it: `docker compose up -d --build backend`.

Write the text yourself. Don't copy it from another app, site or book.

## Example

`bench-press.json`, shortened:

```json
{
  "id": "bench-press",
  "name": "Bench Press",
  "type": "strength",
  "equipment": "barbell",
  "primary_muscles": ["Chest", "Front Deltoids"],
  "secondary_muscles": ["Triceps"],
  "fields": ["weight", "reps"],
  "per_side": false,
  "per_hand": false,
  "bar_kg": 20,
  "similar": ["dumbbell-chest-press", "machine-chest-press"],
  "steps": [
    "Lie with your eyes under the bar and your feet flat on the floor.",
    "Lower the bar under control to the lower part of your chest.",
    "Touch the chest lightly, then drive the bar up."
  ],
  "comment": "The main barbell lift for the chest. Going heavy alone, use safety bars or a spotter."
}
```

## Fields

No others are accepted.

| Field | | Value |
|---|---|---|
| `id` | required | The file's name without `.json`: lower case letters, digits and hyphens. **Never changes**, even if the name does. |
| `name` | required | What the app shows. Unique, without `/`. If you change it, the server renames the exercise in everyone's history and workouts. |
| `aliases` | optional | List of other common names, for search. No other exercise may have them. |
| `type` | required | `"strength"`, `"cardio"` or `"mobility"` |
| `equipment` | required | One of the [equipment](#equipment), or `null` for none |
| `primary_muscles` | required | List of the [muscles](#muscles) it trains (or stretches). At least one. |
| `secondary_muscles` | required | List of muscles that help. May be empty: `[]`. |
| `fields` | required | List of [what is logged](#what-is-logged) for each set. At least one. |
| `per_side` | required | `true` if it is done one side at a time. Reps are then logged per side. |
| `per_hand` | required | `true` if there is one weight in each hand. The weight is then logged per hand. |
| `bar_kg` | optional | Barbell exercises only: the weight of the usual bar, in kg |
| `setup` | optional | List of settings worth remembering: `"incline"` (the notch of the bench), `"damper"` (rowing machine) |
| `suggest` | optional | `false` if it should never be picked for a suggested workout |
| `similar` | required | List of up to 6 ids of exercises that can replace it, the closest first. May be empty. |
| `steps` | required | List of 3 to 6 steps, in plain English |
| `comment` | required | What it is good for, and a tip or two |

Names: equipment first ("Barbell Curtsy Lunge"), singular, and with hyphens in "Close-Grip" and
"Single-Leg".

### Equipment

`"barbell"`, `"dumbbell"`, `"kettlebell"`, `"cable"`, `"machine"`, `"bodyweight"`, `"band"`, `"other"`

### Muscles

Written exactly like this:

| | |
|---|---|
| Upper body, front | `Chest`, `Front Deltoids`, `Middle Deltoids`, `Biceps`, `Neck` |
| Upper body, back | `Lats`, `Trapezius`, `Rear Deltoids`, `Rotator Cuff`, `Triceps`, `Lower Back` |
| Forearms | `Forearm Flexors`, `Forearm Extensors` |
| Core | `Abs`, `Obliques` |
| Legs | `Glutes`, `Quads`, `Hamstrings`, `Adductors`, `Abductors`, `Hip flexor`, `Calves`, `Tibialis anterior` |

Muscle groups (Back, Shoulders and so on) are not stored. They follow from the primary muscles
(`GROUPS` in `backend/exercise_library.py`).

### What is logged

In this order:

| | |
|---|---|
| `weight` | kg |
| `reps` | number |
| `extraWeight` | kg added to a bodyweight exercise |
| `bodyweight` | kg, your own |
| `time` | hours, minutes and seconds |
| `distanceKM` | kilometres, for cardio |
| `distanceM` | metres, for carries and the like |
| `calories` | kcal |
| `time-per-500` | pace: time per 500 m |
| `rpm` | strokes or turns per minute |
| `heartRate` | average, beats per minute |

## The app

The app has these exercises too, for those who use it without a server. When a change here is pushed to
`main`, GitHub puts them in one file ([publish.py](publish.py)), in the release called
[`library`](https://github.com/Johboh/workout-tracker-backend/releases/tag/library). The app looks there about once a week,
so **a change reaches everyone who uses it that way, without a new version of the app**. An app with a
server gets its exercises from the server only.

## Removing one

An exercise whose file is removed stays with those who have used it, as one of their own.
