"""Import and export of workouts (transfer.py), on a database of its own. Run with test.sh."""

# First: it gives the server a database of its own.
from some_library import file as file_of
from some_library import serve

# isort: split
import base64
import csv
import io
import json
import unittest
from contextlib import closing

import appsync
import exercise_edits
import exercise_library
import main
import transfer

HEAD = (
    "workout,start,end,exercise,specialset,weight,bodyweight,extraWeight,distanceKM,distanceM,reps,rpm,"
    "time-per-500,calories,time,warmup,max,fail,checked,setComment,workoutComment,form,sleep,calories,stress"
)
T0 = 1_790_000_000_000  # a Monday in September 2026
HOUR = 3_600_000


def line(start, exercise="Squat", workout="Legs", end=None, special="", weight="", reps="", time="", comment="", **kw):
    v = {
        "workout": workout,
        "start": start,
        "end": T0 * 2 if isinstance(start, str) else start + HOUR if end is None else end,
        "exercise": exercise,
        "specialset": special,
        "weight": weight,
        "reps": reps,
        "time": time,
        "warmup": "false",
        "max": "false",
        "fail": "false",
        "checked": start + 60000 if isinstance(start, int) else "",
        "setComment": comment,
        **kw,
    }
    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow([v.get(c, "") for c in HEAD.split(",")])
    return buf.getvalue()


def file(*lines, head=HEAD):
    return "\r\n".join([head, *lines]) + "\r\n"


def b64(text):
    return base64.b64encode(text if isinstance(text, bytes) else text.encode()).decode()


def body(res):
    """(status, answer) of an endpoint called directly."""
    return (res.status_code, json.loads(res.body)) if hasattr(res, "status_code") else (200, res)


def preview(text):
    return body(transfer.import_preview(transfer.Upload(file=b64(text), filename="log.csv")))


def do_import(text, exercises=None, overlapping=False):
    return body(
        transfer.import_file(
            transfer.Import(file=b64(text), filename="log.csv", exercises=exercises or {}, overlapping=overlapping)
        )
    )


def library(name, fields, **more):
    with closing(main.db()) as conn, conn:
        serve(conn, *exercise_library.BUILTIN.values(), file_of(name, fields=fields, **more), new=False)


def everything():
    """Every row an import could touch."""
    with closing(main.db()) as conn:
        return {
            t: conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall()
            for t in ("workouts", "sets", "exercise_library", "own_exercises", "templates", "imports", "exercise_edits")
        }


def sets(start):
    with closing(main.db()) as conn:
        return [
            json.loads(d)
            for (d,) in conn.execute("SELECT data FROM sets WHERE workout_start = ? ORDER BY idx", (start,))
        ]


class Transfer(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        with closing(main.db()) as conn, conn:
            for t in ("sets", "workouts", "templates", "imports"):
                conn.execute(f"DELETE FROM {t}")
            serve(conn)
        library("Squat", ["weight", "reps"])
        library("Dumbbell Row", ["weight", "reps"])
        library("Devil’s Press", ["weight", "reps"])
        library("Plank", ["bodyweight", "extraWeight", "time"])
        library(
            "Rowing (Machine)", ["distanceKM", "time", "rpm", "time-per-500", "calories", "heartRate"], type="cardio"
        )

    def here(self, start=T0, name="Legs", exercise="Squat", source="app", **values):
        """A workout logged in the app."""
        e = {
            "workout": name,
            "start": start,
            "end": start + HOUR,
            "exercise": exercise,
            "weight": 100,
            "reps": 5,
            "checked": start + 60000,
            **values,
        }
        status, res = body(
            appsync.workout_put("0" * 8 + f"-{start}".replace("-", "a"), appsync.WorkoutUpload(entries=[e]))
        )
        self.assertEqual(201, status, res)
        return res["client_id"]

    # ---------- reading ----------

    def test_new_workouts_come_in_as_they_are_in_the_file(self):
        text = file(
            line(T0 + HOUR * 48, weight="82.5", reps="5", comment='Said "easy", twice'),
            line(T0 + HOUR * 48, "Plank", special="round", bodyweight="72", extraWeight="0", time="00:00:45"),
            line(T0, weight="80", reps="8", warmup="true", workoutComment="Two\nlines"),
        )
        status, p = preview(text)
        self.assertEqual((200, 2, 3), (status, p["counts"]["new"], p["counts"]["new_sets"]), p)
        self.assertEqual([], p["unknown"] + p["unreadable"] + p["matched"] + p["notes"])
        status, r = do_import(text)
        self.assertEqual((200, 2, 3), (status, r["workouts"], r["sets"]))
        a, b = sets(T0 + HOUR * 48)
        self.assertEqual(
            ('Said "easy", twice', 82.5, 5, None), (a["setComment"], a["weight"], a["reps"], a["specialset"])
        )
        self.assertEqual(("round", 72, 0, "00:00:45"), (b["specialset"], b["bodyweight"], b["extraWeight"], b["time"]))
        self.assertEqual((True, "Two\nlines"), (sets(T0)[0]["warmup"], sets(T0)[0]["workoutComment"]))
        w = appsync.workout_get(str(T0))
        self.assertEqual(("import", T0 + HOUR), (w["source"], w["end"]))
        self.assertTrue(w["client_id"])

    def test_the_preview_changes_nothing(self):
        self.here()
        before = everything()
        preview(file(line(T0, weight="1"), line(T0 + HOUR * 30, "Bench Press")))
        self.assertEqual(before, everything())

    def test_importing_the_same_file_twice_adds_nothing(self):
        text = file(line(T0, weight="80", reps="8"))
        do_import(text)
        before = everything()
        self.assertEqual((0, 1), tuple(preview(text)[1]["counts"][k] for k in ("new", "same")))
        self.assertEqual(422, do_import(text)[0])
        self.assertEqual(before, everything())

    def test_a_workout_that_is_here_is_never_touched(self):
        self.here()
        before = everything()
        text = file(line(T0, weight="999", reps="1"), line(T0 + HOUR * 48, weight="80", reps="8"))
        c = preview(text)[1]["counts"]
        self.assertEqual((1, 0, 1), (c["new"], c["same"], c["different"]))
        self.assertEqual(1, do_import(text)[1]["workouts"])
        after = everything()
        for t in ("workouts", "sets"):
            for row in before[t]:
                self.assertIn(row[:9], [r[:9] for r in after[t]])
        self.assertEqual(100, sets(T0)[0]["weight"])

    def test_an_overlapping_workout_is_left_out_unless_asked_for(self):
        self.here(name="Mine")
        text = file(
            line(T0 + HOUR // 2, weight="80", reps="8"),
            line(T0 + HOUR, weight="80", reps="8", workout="Right after"),
            line(T0 - HOUR, weight="70", reps="8", workout="Right before"),
        )
        p = preview(text)[1]
        self.assertEqual((2, 1), (p["counts"]["new"], p["counts"]["overlap"]))
        self.assertEqual("Mine", p["overlap"][0]["other"]["name"])
        r = do_import(text)[1]
        self.assertEqual((2, 1), (r["workouts"], r["overlap_left_out"]))
        self.assertEqual([], sets(T0 + HOUR // 2))
        self.assertEqual(1, do_import(text, overlapping=True)[1]["workouts"])
        self.assertEqual(80, sets(T0 + HOUR // 2)[0]["weight"])

    def test_a_long_workout_around_a_short_one_overlaps(self):
        self.here(T0, name="Long", end=T0 + HOUR * 5)
        self.here(T0 + HOUR, name="Short", end=T0 + HOUR + 1000)
        p = preview(file(line(T0 + HOUR * 4, weight="80", reps="8", end=T0 + HOUR * 6)))[1]
        self.assertEqual((0, 1), (p["counts"]["new"], p["counts"]["overlap"]))

    def test_a_workout_with_an_unreadable_line_is_left_out_whole(self):
        ok = line(T0 + HOUR * 48, weight="80", reps="8")
        for bad, says in (
            (line(T0, weight="heavy", reps="8"), "weight “heavy” is not a number"),
            (line(T0, weight="80", reps="8", warmup="maybe"), "warmup"),
            (line(T0, time="8 min"), "time"),
            (line(T0, exercise="", weight="80"), "no exercise"),
            (line(T0, weight="80", end=T0 - 1), "end must be"),
            (line(T0, weight="80", reps="8") + ",x", "26 values where"),
            (line(T0, weight="80", reps="8")[:-9], "values where"),
        ):
            with self.subTest(bad):
                p = preview(file(line(T0, weight="70", reps="8"), bad, ok))[1]
                self.assertEqual((1, 1, 1), tuple(p["counts"][k] for k in ("new", "unreadable", "unreadable_lines")), p)
                self.assertIn(says, p["unreadable"][0]["message"])
        self.assertEqual(3, p["unreadable"][0]["line"])
        self.assertEqual(1, do_import(file(line(T0, weight="70", reps="8"), bad, ok))[1]["workouts"])
        self.assertEqual([], sets(T0))

    def test_a_line_without_a_start_time_takes_its_workout_with_it(self):
        good, lost = line(T0, weight="80", reps="8"), line("1.79E+12", weight="80", reps="8")
        other = line(T0 + HOUR * 48, weight="80", reps="8", workout="Other")
        for text in (file(good, lost, other), file(lost, good, other), file(other, lost, good)):
            c = preview(text)[1]["counts"]
            self.assertEqual((1, 1), (c["new"], c["unreadable"]))
        unnamed = [line(T0 + HOUR * d, weight="80", workout="") for d in (0, 48)]
        self.assertEqual((2, 0), tuple(preview(file(*unnamed))[1]["counts"][k] for k in ("new", "unreadable")))

    def test_a_quote_too_many_does_not_half_import_its_neighbours(self):
        a = [line(T0 + HOUR * 48 * d, weight="80", reps=str(r), workout=f"W{d}") for d in range(4) for r in range(3)]
        broken = a[4].replace("W1,", '"W1,')
        with_end = a[7].replace("W2,", 'W2",')
        p = preview(file(*a[:4], broken, *a[5:7], with_end, *a[8:]))[1]
        self.assertEqual({"W0", "W3"}, {w["name"] for w in p["new"]}, p)
        comment = a[4].rsplit(",,,,,,", 1)[0] + ',"oops,,,,,'
        p = preview(file(*a[:4], comment, *a[5:7], a[7].rsplit(",,,,,,", 1)[0] + ',end",,,,,', *a[8:]))[1]
        self.assertEqual({"W0", "W3"}, {w["name"] for w in p["new"]}, p)
        self.assertEqual(422, preview(file(*a[:4], broken, *a[5:]))[0])

    def test_sets_that_are_not_together_are_not_taken_for_one_workout(self):
        a, b = line(T0, weight="80", reps="8"), line(T0 + HOUR * 48, weight="80", reps="8")
        p = preview(file(a, b, a, b))[1]  # the file pasted after itself
        self.assertEqual((0, 2), (p["counts"]["new"], p["counts"]["unreadable"]))

    def test_other_ways_to_save_a_csv(self):
        plain = file(line(T0, "Squat", weight="82.5", reps="5", comment="Känns bra"))
        for name, raw in (
            ("utf-8 with a mark", b"\xef\xbb\xbf" + plain.encode()),
            ("utf-16", plain.encode("utf-16")),
            ("windows", plain.encode("cp1252")),
            ("newlines", plain.replace("\r\n", "\n").encode()),
            ("semicolons", plain.replace("82.5", "82_5").replace(",", ";").replace("82_5", "82,5").encode()),
            ("tabs", plain.replace(",", "\t").encode()),
        ):
            with self.subTest(name):
                self.setUp()
                self.assertEqual(1, do_import(raw)[1].get("workouts"))
                e = sets(T0)[0]
                self.assertEqual(("Squat", 82.5, "Känns bra"), (e["exercise"], e["weight"], e["setComment"]))

    def test_files_that_are_something_else(self):
        for raw in (b"", b"  \n", b"\x89PNG\0\0", b"hello", b"title,start_time,exercise_title\nLegs,1,Squat\n"):
            status, r = preview(raw)
            self.assertEqual(422, status, raw)
            self.assertTrue(r["error"].endswith("."), r)
        self.assertEqual(422, body(transfer.import_preview(transfer.Upload(file="not base64!")))[0])
        self.assertEqual(0, preview(file())[1]["workouts"])

    def test_a_start_in_the_future_or_long_ago(self):
        p = preview(file(line(T0 * 5, weight="80"), line(T0, weight="80")))[1]
        self.assertEqual((1, 1), (p["counts"]["new"], p["counts"]["unreadable"]))

    def test_unknown_columns_and_special_sets_are_told(self):
        p = preview(file(line(T0, weight="80", special="superset") + ",7", head=HEAD + ",mood"))[1]
        self.assertEqual(1, p["counts"]["new"])
        self.assertEqual(2, len(p["notes"]), p["notes"])

    # ---------- exercises ----------

    def test_names_that_differ_in_spelling_are_matched(self):
        text = file(line(T0, "devil's  press", weight="20", reps="8"), line(T0, "squat", weight="80", reps="8"))
        p = preview(text)[1]
        self.assertEqual([], p["unknown"])
        self.assertEqual(
            {"devil's  press": "Devil’s Press", "squat": "Squat"}, {m["name"]: m["to"] for m in p["matched"]}
        )
        do_import(text)
        self.assertEqual(["Devil’s Press", "Squat"], [e["exercise"] for e in sets(T0)])

    def test_an_unknown_exercise_needs_a_decision(self):
        text = file(line(T0, "Bent Over DB Row", weight="30", reps="8"), line(T0, weight="80", reps="8"))
        u = preview(text)[1]["unknown"]
        self.assertEqual(
            [("Bent Over DB Row", 1, 1, ["weight", "reps"])],
            [(x["name"], x["sets"], x["workouts"], x["fields"]) for x in u],
        )
        self.assertEqual("Dumbbell Row", u[0]["suggestions"][0])
        before = everything()
        status, r = do_import(text)
        self.assertEqual((422, "Bent Over DB Row"), (status, r.get("exercise")))
        self.assertEqual(422, do_import(text, {"Bent Over DB Row": {"to": "No Such Thing"}})[0])
        self.assertEqual(before, everything())
        self.assertEqual(200, do_import(text, {"Bent Over DB Row": {"to": "Dumbbell Row"}})[0])
        self.assertEqual(["Dumbbell Row", "Squat"], [e["exercise"] for e in sets(T0)])

    def test_the_suggestions_mind_the_equipment(self):
        for n in (
            "Barbell Hack Squat",
            "Dumbbell Squat",
            "Belt Squat",
            "Flywheel Bent Over Row",
            "Barbell Row",
            "Bench Press",
            "Dumbbell Bench Press",
            "Smith Machine Bench Press",
            "Triceps Pushdown With Bar",
            "Lateral Raise",
            "Cable Lateral Raise",
            "Leg Extension",
            "Machine Back Extension",
        ):
            library(n, ["weight", "reps"])
        with closing(main.db()) as conn:
            lib = transfer.Library(conn)
        for name, first in (
            ("Barbell Squat", "Squat"),
            ("Squat (Barbell)", "Squat"),
            ("Bent Over DB Row", "Dumbbell Row"),
            ("Bench Press (Barbell)", "Bench Press"),
            ("Bench Press (Dumbbell)", "Dumbbell Bench Press"),
            ("Bench Press - Smith", "Smith Machine Bench Press"),
            ("Lateral Raise (Cable)", "Cable Lateral Raise"),
            ("Leg Extension (Machine)", "Leg Extension"),
            ("Triceps Pushdown", "Triceps Pushdown With Bar"),
        ):
            self.assertEqual(
                first, lib.similar(name, ["weight", "reps"])[0][1], (name, lib.similar(name, ["weight", "reps"]))
            )
        self.assertEqual([], lib.similar("Zumba", ["time"]))

    def test_leaving_an_exercise_out(self):
        text = file(
            line(T0, "Zumba", time="00:30:00"),
            line(T0, weight="80", reps="8"),
            line(T0 + HOUR * 48, "Zumba", time="00:30:00"),
        )
        r = do_import(text, {"Zumba": {"skip": True}})[1]
        self.assertEqual((1, 1, 2), (r["workouts"], r["sets"], r["skipped_sets"]))
        self.assertEqual([], sets(T0 + HOUR * 48))

    def test_creating_an_exercise(self):
        text = file(
            line(T0, "Sled Push", weight="60", distanceM="20"),
            line(T0, "sled push", weight="70", distanceM="20"),
            line(T0, "Assault Runner", distanceKM="2", time="00:09:00"),
        )
        self.assertEqual(["Sled Push", "Assault Runner"], [u["name"] for u in preview(text)[1]["unknown"]])
        r = do_import(text, {"Sled Push": {"create": True}, "Assault Runner": {"create": True}})[1]
        self.assertEqual(["Assault Runner", "Sled Push"], r["created_exercises"])
        self.assertEqual(["Sled Push", "Sled Push", "Assault Runner"], [e["exercise"] for e in sets(T0)])
        e = main.exercise("Sled Push")
        self.assertEqual((True, "strength", ["weight", "distanceM"]), (e["custom"], e["type"], e["fields"]))
        self.assertEqual("cardio", main.exercise("Assault Runner")["type"])
        self.assertEqual(
            200,
            body(
                exercise_edits.exercise_edit(
                    "Sled Push", exercise_edits.ExerciseEdit(set={"primary_muscles": ["Quads"], "equipment": "other"})
                )
            )[0],
        )
        self.assertTrue(main.stats(all=True)["success"])

    def test_another_name_for_an_exercise(self):
        library("Farmer's Walk", ["weight", "distanceM"], aliases=["Farmer's Carry"])
        with closing(main.db()) as conn, conn:
            exercise_library.add_former(conn, "Farmer's Walk", "Heavy Walk")
        p = preview(file(line(T0, "farmer’s carry"), line(T0, "Heavy Walk")))[1]
        self.assertEqual([], p["unknown"])
        self.assertEqual({"Farmer's Walk"}, {m["to"] for m in p["matched"]})

    def test_only_what_is_imported_needs_decisions(self):
        self.here(exercise="Squat")
        text = file(
            line(T0, "Old Name", weight="100", reps="5"),
            line(T0 + 1000, "Other Name", weight="1"),
            line(T0 + HOUR * 48, weight="80", reps="8"),
        )
        self.assertEqual(
            [("Other Name", True)], [(u["name"], u["only_in_overlapping"]) for u in preview(text)[1]["unknown"]]
        )
        self.assertEqual(200, do_import(text)[0])
        self.assertEqual(422, do_import(text, overlapping=True)[0])

    def test_a_decision_is_exactly_one_thing(self):
        for d in ({}, {"to": "Squat", "skip": True}, {"create": True, "skip": True}):
            with self.assertRaises(ValueError):
                transfer.Decision(**d)

    # ---------- undo ----------

    def test_undo_restores_what_was_there(self):
        self.here()
        before = everything()
        text = file(
            line(T0 + HOUR * 48, "Sled Push", weight="60", distanceM="20"), line(T0 + HOUR * 72, weight="80", reps="8")
        )
        iid = do_import(text, {"Sled Push": {"create": True}})[1]["id"]
        self.assertEqual((2, None), tuple(transfer.imports()["imports"][0][k] for k in ("left", "undone_at")))
        r = body(transfer.import_undo(iid))[1]
        self.assertEqual((2, 0, ["Sled Push"]), (r["workouts"], r["kept"], r["removed_exercises"]))
        after = everything()
        for t in before:
            if t != "imports":
                self.assertEqual(before[t], after[t], t)
        self.assertEqual(409, body(transfer.import_undo(iid))[0])
        self.assertEqual(404, body(transfer.import_undo(999))[0])
        self.assertTrue(transfer.imports()["imports"][0]["undone_at"])

    def test_undo_keeps_a_workout_edited_since_and_its_exercise(self):
        text = file(line(T0, "Sled Push", weight="60", distanceM="20"), line(T0 + HOUR * 48, weight="80", reps="8"))
        iid = do_import(text, {"Sled Push": {"create": True}})[1]["id"]
        w = appsync.workout_get(str(T0))
        status, _ = body(
            appsync.workout_put(w["client_id"], appsync.WorkoutUpload(entries=[dict(w["entries"][0], weight=65)]))
        )
        self.assertEqual(200, status)
        self.assertEqual("import", appsync.workout_get(str(T0))["source"])
        r = body(transfer.import_undo(iid))[1]
        self.assertEqual((1, 1, []), (r["workouts"], r["kept"], r["removed_exercises"]))
        self.assertEqual(65, sets(T0)[0]["weight"])

    # ---------- export, and back ----------

    def test_an_export_comes_back_the_same(self):
        self.here(setup={"incline": 3}, heartRate=None, setComment='a "quote", a comma\nand a line', weight=22.5)
        self.here(
            T0 + HOUR * 48,
            "Row",
            "Rowing (Machine)",
            weight=None,
            reps=None,
            distanceKM=2,
            heartRate=151,
            time="00:08:00",
            setup={"damper": 7},
            **{"time-per-500": 120.5},
        )
        there = {s: sets(s) for s in (T0, T0 + HOUR * 48)}
        text = transfer.export_csv().body
        self.assertEqual(2, preview(text)[1]["counts"]["same"])
        with closing(main.db()) as conn, conn:
            conn.execute("DELETE FROM workouts")
        self.assertEqual(2, do_import(text)[1]["workouts"])
        self.assertEqual(there, {s: sets(s) for s in there})

    def test_an_export_for_other_apps_has_only_their_columns(self):
        self.here(setup={"incline": 3})
        text = transfer.export_csv(own=False).body.decode()
        self.assertEqual(HEAD, text.split("\r\n")[0])
        self.assertEqual((1, 0), tuple(preview(text)[1]["counts"][k] for k in ("same", "different")))
        self.assertEqual(HEAD + ",heartRate,incline,damper", transfer.export_csv().body.decode().split("\r\n")[0])

    def test_the_dates_of_an_export(self):
        for d in range(3):
            self.here(T0 + HOUR * 24 * d, name=f"W{d}")
        day = appsync.datetime.fromtimestamp((T0 + HOUR * 24) / 1000).date()
        rows = transfer.export_csv(start_date=day, end_date=day).body.decode().splitlines()
        self.assertEqual(["W1"], [r.split(",")[0] for r in rows[1:]])

    def test_the_list_of_workouts_says_how_many_there_are(self):
        for d in range(3):
            self.here(T0 + HOUR * 24 * d)
        r = appsync.workouts_list(limit=2)
        self.assertEqual((2, 3), (len(r["workouts"]), r["total"]))

    def test_the_values_of_an_upload_are_numbers(self):
        # The app cannot read a history with a text among them, such as a pace of "00:02:14".
        entry = {"workout": "Row", "start": T0, "end": T0 + HOUR, "exercise": "Rowing (Machine)"}
        for column in ("weight", "distanceKM", "reps", "rpm", "time-per-500", "calories"):
            appsync._check_entries([{**entry, column: 134}])
            with self.assertRaisesRegex(ValueError, f"{column} must be a number"):
                appsync._check_entries([{**entry, column: "00:02:14"}])

    def test_what_the_phone_imported_before_it_had_a_server(self):
        e = {"workout": "Legs", "start": T0, "end": T0 + HOUR, "exercise": "Squat", "weight": 60, "reps": 5}
        cid = "33333333-3333-4333-8333-333333333333"
        for source in ("import", "app"):  # edited later: still imported
            appsync.workout_put(cid, appsync.WorkoutUpload(entries=[{**e, "reps": len(source)}], source=source))
            self.assertEqual("import", appsync.workouts_list()["workouts"][0]["source"])

    def test_the_server_has_an_id_that_stays(self):
        self.assertRegex(main.health()["id"], r"^[0-9a-f-]{36}$")
        main.init_db()
        with closing(main.db()) as conn:
            self.assertEqual([(main.health()["id"],)], conn.execute("SELECT id FROM server").fetchall())


if __name__ == "__main__":
    unittest.main()
