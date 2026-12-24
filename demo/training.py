"""Made-up training for the example page: a year and a bit of somebody who lifts three times a week and
rows in between. The same every time for the same day."""

import random
import uuid
from datetime import UTC, datetime, timedelta

DAYS = 420
ROWING = "Rowing (Machine)"

# exercise: (sets, reps from, reps to, start weight, step in kg). When all sets reach the upper number of
# reps, the weight goes up a step.
LIFTS = {
    "Bench Press": (3, 6, 10, 50, 2.5),
    "Incline Dumbbell Press": (3, 8, 12, 16, 2),
    "Overhead Press": (3, 6, 10, 30, 2.5),
    "Dumbbell Lateral Raise": (3, 10, 15, 7, 1),
    "Triceps Pushdown with Rope": (3, 10, 15, 17.5, 2.5),
    "Deadlift": (3, 5, 8, 80, 5),
    "Barbell Row": (3, 8, 12, 40, 2.5),
    "Lat Pulldown": (3, 8, 12, 45, 5),
    "Face Pull": (3, 12, 15, 15, 2.5),
    "Hammer Curl": (3, 8, 12, 10, 1),
    "Squat": (4, 6, 10, 60, 2.5),
    "Romanian Deadlift": (3, 8, 12, 50, 2.5),
    "Dumbbell Bulgarian Split Squat": (3, 8, 12, 10, 2),
    "Standing Calf Raise": (3, 10, 15, 40, 5),
}
WARM_UP = ("Bench Press", "Deadlift", "Squat")
SETUP = {"Incline Dumbbell Press": {"incline": 3}}

DAYS_OF_LIFTING = {
    "Push day": [
        "Bench Press",
        "Incline Dumbbell Press",
        "Overhead Press",
        "Dumbbell Lateral Raise",
        "Triceps Pushdown with Rope",
    ],
    "Pull day": ["Deadlift", "Pull-Up", "Barbell Row", "Lat Pulldown", "Face Pull", "Hammer Curl"],
    "Leg day": [
        "Squat",
        "Romanian Deadlift",
        "Dumbbell Bulgarian Split Squat",
        "Standing Calf Raise",
        "Hanging Leg Raise",
        "Plank",
    ],
}
NOTES = {
    "Push day": "Two minutes of rest after the bench press, 90 seconds after the others.",
    "Pull day": "Deadlift first, while fresh.",
    "Leg day": None,
    "Kettlebell mix": "Every minute on the minute, then three rounds.",
    "Easy row": "Calm enough to talk.",
}


def clock(seconds):
    s = round(seconds)
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02}"


def _id(rng):
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


class Athlete:
    def __init__(self, rng):
        self.rng = rng
        self.lifts = {n: [start, low] for n, (_, low, _, start, _) in LIFTS.items()}
        self.pull_ups, self.leg_raises, self.plank = 4.0, 8.0, 45.0
        self.pace = 138.0  # seconds per 500 m
        self.swing = 16

    def lift(self, name):
        sets, low, high, _, step = LIFTS[name]
        weight, reps = self.lifts[name]
        out = []
        if name in WARM_UP:
            out.append({"weight": round(weight * 0.5 / 2.5) * 2.5, "reps": 8, "warmup": True})
        done = [max(1, reps - (i > 1 and self.rng.random() < 0.5)) for i in range(sets)]
        out += [{"weight": weight, "reps": r} for r in done]
        if min(done) >= high:
            self.lifts[name] = [weight + step, low]
        elif self.rng.random() < 0.3:  # not every session is a better one
            self.lifts[name][1] = min(high, reps + 1)
        return out

    def exercise(self, name):
        r = self.rng
        if name in LIFTS:
            sets = self.lift(name)
        elif name == "Pull-Up":
            self.pull_ups += 0.12
            sets = [{"reps": max(1, int(self.pull_ups) - i)} for i in range(3)]
        elif name == "Hanging Leg Raise":
            self.leg_raises += 0.12
            sets = [{"reps": int(self.leg_raises) - (i == 2)} for i in range(3)]
        else:
            self.plank += 1.1
            sets = [{"time": clock(self.plank // 5 * 5)} for _ in range(3)]
        for s in sets:
            if name in SETUP:
                s["setup"] = SETUP[name]
        return [("", name, s, r.randint(110, 160)) for s in sets]

    def row(self, km):
        self.pace = max(121.0, self.pace - 0.13)
        pace = self.pace + (km - 5) * 0.8 + self.rng.uniform(-1.5, 1.5)
        s = {
            "distanceKM": km,
            "time": clock(pace * km * 2),
            "time-per-500": round(pace, 1),  # seconds
            "rpm": self.rng.randint(22, 26),
            "heartRate": self.rng.randint(138, 158),
            "setup": {"damper": 5},
        }
        return [("", ROWING, s, round(pace * km * 2) + 60)]

    def kettlebells(self):
        if self.rng.random() < 0.3:
            self.swing = min(28, self.swing + 4)
        out = []
        for _ in range(5):
            out.append(("emom", "Kettlebell Swing", {"weight": self.swing, "reps": 15}, 60))
            out.append(("emom", "Push-Up", {"reps": 10}, 60))
        for _ in range(3):
            out.append(("round", "Goblet Squat", {"weight": self.swing, "reps": 10}, 50))
            out.append(("round", "Farmer's Walk", {"weight": self.swing, "distanceM": 40}, 60))
            out.append(("round", "Burpee", {"reps": 8}, 90))
        return out


def workouts(today):
    """[(client id, workout name, entries)], oldest first. Nothing on the day itself."""
    rng = random.Random(7)
    a = Athlete(rng)
    out = []
    lifting = 0
    first = today - timedelta(days=DAYS)
    away = [(150, 160), (292, 298)]  # days without training: a holiday and a cold
    for n in range(DAYS):
        day = first + timedelta(days=n)
        if any(x <= n <= y for x, y in away):
            continue
        weekday = day.weekday()
        if n != DAYS - 1 and rng.random() < 0.1:  # something came up; not the last day, to have one yesterday
            continue
        if weekday in (0, 2, 4) or n == DAYS - 1:
            name = list(DAYS_OF_LIFTING)[lifting % 3]
            lifting += 1
            sets = (a.row(2) if rng.random() < 0.4 else []) + [s for x in DAYS_OF_LIFTING[name] for s in a.exercise(x)]
        elif weekday == 1:
            name, sets = "Easy row", a.row(rng.choice([5, 5, 5, 6, 7.5, 10]))
        elif weekday == 5 and rng.random() < 0.6:
            name, sets = "Kettlebell mix", a.kettlebells()
        else:
            continue
        begin = datetime(day.year, day.month, day.day, rng.choice([10, 11, 11, 12]), rng.randrange(60), tzinfo=UTC)
        start = int(begin.timestamp() * 1000) + rng.randrange(60_000)
        t, entries = start, []
        for special, exercise, values, seconds in sets:
            t += seconds * 1000
            entries.append({"specialset": special, "exercise": exercise, "checked": t, **values})
        for e in entries:
            e.update(workout=name, start=start, end=t + 60_000)
        out.append((_id(rng), name, entries))
    return out
