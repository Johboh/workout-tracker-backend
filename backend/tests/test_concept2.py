"""Import of a Concept2 monitor's logbook (concept2.py), on a database of its own. Run with test.sh."""

# First: it gives the server a database of its own.
from some_library import file as file_of
from some_library import serve

# isort: split
import json
import unittest
from contextlib import closing
from datetime import datetime

import appsync
import concept2
import exercise_library
import main
import transfer
from test_transfer import b64, body

HEAD = (
    "Concept2 Utility - Version 7.18.00\r\nLog Data for:;Somebody\r\n"
    ";;;;;Total Workout Results;;;;Split or Work Interval Results;;;;Results Calculated by Formulas;;;"
    "Interval Rest Results\r\n"
    ";Name;Date;Time of Day;Workout Name;Time;Meters;Avg SPM;Avg Heart Rate;Time;Meters;SPM;Heart Rate;/500m;"
    "Cal/hr;Watt;Time;Meters;Heart Rate\r\n\r\n"
)
ROW, SKI, BIKE, CYCLING = "Rowing (Machine)", "Ski Erg", "Bike Erg", "Cycling"
DAY = "2026-10-05"
MINUTE = 60_000


def ms(day, clock):
    return int(datetime.fromisoformat(f"{day}T{clock}").astimezone().timestamp() * 1000)


def pace(total, metres):
    sec = concept2._seconds(total) / metres * 500
    return sec, f"{int(sec // 60):02d}:{sec % 60:04.1f}"


def piece(total="08:00.0", metres=2000, clock="06:14", day=DAY, spm=30, hr=0, cal=997):
    """An entry of the log: its totals, and two splits."""
    start = f";Somebody;{day};{clock};{metres}m;"
    p = pace(total, metres)[1]
    split = f"{start};;;;04:00.0;{metres // 2};{spm};{hr};{p};{cal};203\r\n"
    return f"{start}{total};{metres};{spm};{hr};;;;;{p};{cal};203\r\n{split}{split}\r\n"


def log(*pieces):
    return HEAD + "".join(pieces)


def preview(text):
    return body(concept2.concept2_preview(transfer.Upload(file=b64(text), filename="LogBook.csv")))


def do_import(text, entries):
    return body(concept2.concept2_import(concept2.ImportLog(file=b64(text), filename="LogBook.csv", entries=entries)))


class Concept2(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        with closing(main.db()) as conn, conn:
            for t in ("sets", "workouts", "templates", "imports", "import_changes", "concept2_entries"):
                conn.execute(f"DELETE FROM {t}")
            cardio = ["time", "distanceKM", "calories", "heartRate"]
            serve(
                conn,
                file_of("Squat"),
                file_of(ROW, "rowing-machine", type="cardio", fields=cardio),
                file_of(SKI, "ski-erg", type="cardio", fields=cardio),
                file_of(BIKE, "bike-erg", type="cardio", fields=cardio),
                file_of(CYCLING, "cycling", type="cardio", fields=cardio),
            )
        self.made = 0

    def here(self, *sets, day=DAY, clock="05:00", name="Morning", client_id=None):
        """A workout logged in the app: (exercise, km, time, {more}) for each set. Returns its client_id."""
        start = ms(day, clock)
        self.made += 1
        cid = client_id or f"00000000-0000-4000-8000-{self.made:012}"
        entries = [
            {
                "workout": name,
                "start": start,
                "end": start + 60 * MINUTE,
                "exercise": x,
                "distanceKM": km,
                "time": t,
                "checked": start + (i + 1) * MINUTE,
                **(more[0] if more else {}),
            }
            for i, (x, km, t, *more) in enumerate(sets)
        ]
        status, res = body(appsync.workout_put(cid, appsync.WorkoutUpload(entries=entries)))
        self.assertIn(status, (200, 201), res)
        return cid

    def sets(self, client_id):
        status, res = body(appsync.workout_get(client_id))
        self.assertEqual(200, status)
        return res["entries"]

    def workouts(self):
        return body(appsync.workouts_list())[1]["workouts"]

    def rows(self, text, **counts):
        """The preview's rows by the distance and time, after a look at its counts."""
        status, p = preview(text)
        self.assertEqual(200, status, p)
        self.assertEqual(
            {"same": 0, "update": 0, "ask": 0, "earlier": 0, "unreadable": 0, **counts}, p["counts"], p["rows"]
        )
        return p["rows"]

    # ---------- reading ----------

    def test_reads_totals_and_leaves_the_splits(self):
        text = log(piece("08:01.0", 2000, "06:12", spm=31, hr=143, cal=992), piece("1:02:03.4", 14000, "07:30"))
        a, b = self.rows(text, ask=2)
        self.assertEqual((14000, 3723.4), (a["metres"], a["sec"]))
        self.assertEqual((2000, 481, 31, 143, 120.2), (b["metres"], b["sec"], b["rpm"], b["heart_rate"], b["pace"]))
        self.assertEqual(ms(DAY, "06:12"), b["ended"])
        self.assertEqual(ms(DAY, "06:12") - 481_000, b["start"])

    def test_other_files_are_refused(self):
        self.assertEqual(422, preview("workout,start,exercise\r\n")[0])
        self.assertEqual(422, preview("Concept2 Utility\r\nnothing\r\n")[0])
        status, e = body(transfer.import_preview(transfer.Upload(file=b64(log(piece())))))
        self.assertEqual((422, "concept2"), (status, e["kind"]))
        self.assertIn("web page", e["error"])

    def test_a_line_that_cannot_be_read_is_named(self):
        text = log(piece(), piece(day="10/5/2026"), piece().replace("08:00.0", "8 minutes"))
        status, p = preview(text)
        self.assertEqual((1, 2), (p["entries"], p["counts"]["unreadable"]))
        self.assertEqual([10, 14], [x["line"] for x in p["unreadable"]])

    def test_an_empty_logbook(self):
        self.assertEqual([], self.rows(log()))

    # ---------- finding the set ----------

    def test_an_entry_updates_the_set_with_its_distance(self):
        cid = self.here(("Squat", None, None, {"weight": 100, "reps": 5}), (ROW, 2, "00:08:00"))
        text = log(piece(hr=140))
        (r,) = self.rows(text, update=1)
        self.assertEqual(f"{cid}:1", r["set"])
        self.assertEqual(
            {"calories": [None, 133], "time-per-500": [None, 120], "rpm": [None, 30], "heartRate": [None, 140]},
            r["sets"][0]["changes"],
        )
        before = self.sets(cid)
        status, res = do_import(text, {r["key"]: {"set": r["set"]}})
        self.assertEqual((200, 1, 0), (status, res["updates"], res["workouts"]))
        after = self.sets(cid)
        self.assertEqual(before[0], after[0])
        self.assertEqual({**before[1], "calories": 133, "time-per-500": 120, "rpm": 30, "heartRate": 140}, after[1])
        self.assertEqual(1, len(self.workouts()))
        self.assertEqual([], self.rows(text, same=1))

    def test_a_clock_that_is_wrong_does_not_matter(self):
        self.here((ROW, 2, "00:08:00"), clock="05:00")
        self.rows(log(piece(clock="21:40")), update=1)

    def test_what_is_as_good_as_the_same_is_left_alone(self):
        self.here((ROW, 2, "00:08:01", {"calories": 134, "rpm": 30, "time-per-500": 120.1}))
        self.assertEqual([], self.rows(log(piece("08:00.4")), same=1))

    def test_the_only_entry_and_the_only_set_of_a_day_are_the_same(self):
        self.here((SKI, 1.5, "00:07:00"), (CYCLING, 12, "00:30:00"))
        (r,) = self.rows(log(piece()), update=1)
        changes = r["sets"][0]["changes"]
        self.assertEqual(([1.5, 2], ["00:07:00", "00:08:00"]), (changes["distanceKM"], changes["time"]))

    def test_cycling_is_only_the_same_by_its_distance(self):
        self.here((CYCLING, 12, "00:30:00"))
        self.rows(log(piece()), ask=1)
        self.here((CYCLING, 2, "00:08:00"), day="2026-10-06")
        (r, _) = self.rows(log(piece(), piece(day="2026-10-06")), ask=1, update=1)
        self.assertNotIn("time-per-500", r["sets"][0]["changes"])

    def test_several_sets_go_by_their_time(self):
        cid = self.here((ROW, 2, "00:08:01"), (SKI, 0.5, "00:02:08"), (SKI, 0.5, "00:02:05"))
        text = log(piece("08:01.0", 2000, "06:10"), piece("02:07.9", 500, "06:15"), piece("02:05.2", 500, "06:25"))
        rows = self.rows(text, update=3)
        self.assertEqual([f"{cid}:2", f"{cid}:1", f"{cid}:0"], [r["set"] for r in rows])

    def test_as_many_entries_as_sets_go_in_order(self):
        cid = self.here((SKI, 0.5, None), (SKI, 0.5, None))
        rows = self.rows(log(piece("02:07.9", 500, "06:15"), piece("02:05.2", 500, "06:25")), update=2)
        self.assertEqual([f"{cid}:1", f"{cid}:0"], [r["set"] for r in rows])

    def test_when_in_doubt_it_asks(self):
        # one entry, two sets it can be
        self.here((SKI, 0.5, None), (SKI, 0.5, None))
        (r,) = self.rows(log(piece("02:05.0", 500)), ask=1)
        self.assertEqual((None, 2), (r["set"], len(r["sets"])))
        # as far and as long on two machines
        self.here((ROW, 0.5, "00:02:05"), (SKI, 0.5, "00:02:05"), day="2026-10-06")
        self.rows(log(piece("02:05.0", 500, day="2026-10-06")), ask=1)
        # another distance, and not the only entry
        self.here((ROW, 5, "00:21:00"), day="2026-10-07")
        self.rows(log(piece("02:05.0", 500, day="2026-10-07"), piece("02:05.0", 500, "07:00", day="2026-10-07")), ask=2)

    def test_after_midnight_the_sets_of_the_day_before_can_be_chosen(self):
        cid = self.here((ROW, 2, "00:08:00"), clock="23:30")
        (r,) = self.rows(log(piece(day="2026-10-06", clock="00:20")), ask=1)
        self.assertEqual([f"{cid}:0"], [s["id"] for s in r["sets"]])

    # ---------- new workouts ----------

    def test_a_workout_of_its_own(self):
        text = log(piece("08:01.0", 2000, "06:12", spm=31, hr=143, cal=992))
        (r,) = self.rows(text, ask=1)
        status, res = do_import(text, {r["key"]: {"new": ROW}})
        self.assertEqual((200, 1, 0), (status, res["workouts"], res["updates"]), res)
        (w,) = self.workouts()
        self.assertEqual(("Rowing", "concept2", ms(DAY, "06:12")), (w["name"], w["source"], w["end"]))
        (s,) = self.sets(w["client_id"])
        want = {"time": "00:08:01", "distanceKM": 2, "calories": 133, "time-per-500": 120.2, "rpm": 31}
        self.assertEqual({**want, "heartRate": 143}, {k: s[k] for k in [*want, "heartRate"]})
        self.assertEqual((w["end"], ROW), (s["checked"], s["exercise"]))
        self.assertEqual([], self.rows(text, same=1))

    def test_a_workout_with_another_start(self):
        text = log(piece())
        start = ms("2026-10-04", "17:00")
        do_import(text, {preview(text)[1]["rows"][0]["key"]: {"new": SKI, "start": start}})
        (w,) = self.workouts()
        self.assertEqual(("Ski Erg", start, start + 480_000), (w["name"], w["start"], w["end"]))
        self.assertEqual([], self.rows(text, same=1))  # found again, though on another day

    def test_a_bike_counts_for_half(self):
        # From a public log: 20827 m in 45:00 is 161 W and 634 calories.
        text = log(piece("45:00.0", 20827, cal=4700, spm=63))
        do_import(text, {preview(text)[1]["rows"][0]["key"]: {"new": BIKE}})
        (s,) = self.sets(self.workouts()[0]["client_id"])
        self.assertAlmostEqual(634, s["calories"], delta=8)
        self.assertEqual((20.827, 63, None), (s["distanceKM"], s["rpm"], s["time-per-500"]))

    def test_two_workouts_do_not_start_at_the_same_time(self):
        text = log(piece(clock="06:00"), piece(clock="07:00"))
        start = ms(DAY, "08:00")
        do_import(text, {r["key"]: {"new": ROW, "start": start} for r in preview(text)[1]["rows"]})
        self.assertEqual([start + 1, start], [w["start"] for w in self.workouts()])

    # ---------- not twice ----------

    def test_what_is_left_out_stays_out(self):
        text = log(piece(), piece(clock="07:00", metres=1900))
        a, b = self.rows(text, ask=2)
        status, res = do_import(text, {a["key"]: {"skip": True}})
        self.assertEqual((200, None, 1), (status, res["id"], res["left_out"]))
        self.assertEqual([], transfer.imports()["imports"])
        rows = {r["key"]: r for r in self.rows(text, ask=1, earlier=1)}
        self.assertEqual("left out", rows[a["key"]]["before"])
        self.assertEqual(200, do_import(text, {a["key"]: {"new": ROW}})[0])  # but can be asked for
        self.rows(text, ask=1, same=1)

    def test_one_left_out_does_not_count(self):
        text = log(piece(clock="06:00", metres=500), piece(clock="07:00", metres=1900))
        self.here((ROW, 2.5, None))
        _, warm_up = self.rows(text, ask=2)
        do_import(text, {warm_up["key"]: {"skip": True}})
        self.rows(text, update=1, earlier=1)

    def test_a_deleted_workout_does_not_come_back(self):
        cid = self.here((ROW, 2, "00:08:00", {"calories": 133, "rpm": 30, "time-per-500": 120}))
        text = log(piece(), piece(day="2026-10-06"))
        (r,) = self.rows(text, same=1, ask=1)
        do_import(text, {r["key"]: {"new": ROW}})
        for w in self.workouts():
            appsync.workout_delete(w["client_id"])
        rows = self.rows(text, earlier=2)
        self.assertEqual({"imported"}, {r["before"] for r in rows})
        self.assertNotIn(cid, [w["client_id"] for w in self.workouts()])

    def test_an_edited_set_is_not_updated_again(self):
        cid = self.here((ROW, 2, "00:08:00"))
        text = log(piece())
        (r,) = self.rows(text, update=1)
        do_import(text, {r["key"]: {"set": r["set"]}})
        self.here((ROW, 2.1, "00:08:30", {"calories": 150}), client_id=cid)
        self.assertEqual([], self.rows(text, same=1))

    def test_one_without_a_choice_is_there_next_time(self):
        text = log(piece(), piece(clock="07:00"))
        a, _ = self.rows(text, ask=2)
        do_import(text, {a["key"]: {"new": ROW}})
        self.rows(text, ask=1, same=1)

    # ---------- undo ----------

    def test_undo_gives_the_old_values_back(self):
        cid = self.here((ROW, 2, "00:08:03", {"calories": 120}))
        text = log(piece(hr=140), piece(day="2026-10-06"))
        before = self.sets(cid)
        b, a = self.rows(text, update=1, ask=1)
        _, res = do_import(text, {a["key"]: {"set": a["set"]}, b["key"]: {"new": SKI}})
        self.assertNotEqual(before, self.sets(cid))
        (i,) = transfer.imports()["imports"]
        self.assertEqual((1, 1, 1, "concept2"), (i["left"], i["updates_left"], i["updates"], i["kind"]))
        status, u = body(transfer.import_undo(res["id"]))
        self.assertEqual((200, 1, 0, 1, 0), (status, u["workouts"], u["kept"], u["updates"], u["updates_kept"]))
        self.assertEqual(before, self.sets(cid))
        self.assertEqual([cid], [w["client_id"] for w in self.workouts()])
        self.rows(text, update=1, ask=1)  # as if it had not been
        self.assertEqual(0, transfer.imports()["imports"][0]["updates_left"])

    def test_undo_leaves_a_set_edited_since(self):
        cid = self.here((ROW, 2, "00:08:00"))
        text = log(piece())
        (r,) = self.rows(text, update=1)
        _, res = do_import(text, {r["key"]: {"set": r["set"]}})
        self.here((ROW, 2, "00:08:00", {"calories": 150}), client_id=cid)
        edited = self.sets(cid)
        _, u = body(transfer.import_undo(res["id"]))
        self.assertEqual((0, 1), (u["updates"], u["updates_kept"]))
        self.assertEqual(edited, self.sets(cid))

    # ---------- all or nothing ----------

    def test_a_wrong_choice_changes_nothing(self):
        cid = self.here((ROW, 2, "00:08:00"), ("Squat", None, None, {"reps": 5}))
        text = log(piece(), piece("08:30.0", clock="07:00"), piece(day="2026-10-06"))
        other, second, first = self.rows(text, update=1, ask=2)
        good = {first["key"]: {"set": f"{cid}:0"}}
        for more, status in (
            ({"no such entry": {"skip": True}}, 422),
            ({second["key"]: {"set": f"{cid}:0"}}, 422),  # the same set twice
            ({second["key"]: {"set": f"{cid}:1"}}, 409),  # not a machine
            ({other["key"]: {"set": f"{cid}:0"}}, 409),  # not that day
            ({other["key"]: {"new": "Squat"}}, 422),
            ({other["key"]: {"new": ROW, "start": 10**12 * 9}}, 422),
        ):
            before = self.sets(cid)
            self.assertEqual(status, do_import(text, {**good, **more})[0], more)
            self.assertEqual(before, self.sets(cid))
            self.assertEqual([], transfer.imports()["imports"])
        self.assertEqual(422, do_import(text, {})[0])
        self.assertEqual(200, do_import(text, good)[0])
        self.assertEqual(409, do_import(text, good)[0])  # it is here now

    def test_an_exercise_with_another_name(self):
        with closing(main.db()) as conn, conn:
            serve(conn, {**exercise_library.BUILTIN["rowing-machine"], "name": "Row Erg"}, new=False)
        text = log(piece())
        self.assertEqual(["Row Erg"], preview(text)[1]["machines"])
        self.assertEqual(200, do_import(text, {preview(text)[1]["rows"][0]["key"]: {"new": "Row Erg"}})[0])

    def test_a_choice_is_one_thing(self):
        for wrong in ({}, {"skip": True, "new": ROW}, {"skip": True, "start": 1}, {"set": "a", "new": ROW}):
            with self.assertRaises(ValueError):
                concept2.Choice(**wrong)
        self.assertEqual({"skip": True}, json.loads(concept2.Choice(skip=True).model_dump_json(exclude_defaults=True)))


if __name__ == "__main__":
    unittest.main()
