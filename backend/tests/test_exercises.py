"""The exercise library: the files, your own exercises, edits, and names that change. Run with test.sh."""

# First: it gives the server a database of its own.
from some_library import file, serve

# isort: split
import json
import os
import tempfile
import unittest
from contextlib import closing

import appsync
import body as figure
import exercise_edits as x
import exercise_library
import lucky
import main
import tools

STEPS = ["Stand with the bar on your back.", "Squat & stand up."]
SQUAT = file(
    "Squat",
    "squat",
    equipment="barbell",
    bar_kg=20,
    steps=STEPS,
    comment="Go deep.\n\nBrace.",
    aliases=["Back Squat"],
    similar=["walk", "squat-2"],
)
WALK = file(
    "Farmers Walk",
    "walk",
    fields=["weight", "distanceM"],
    per_hand=True,
    primary_muscles=["Forearm Flexors", "Trapezius"],
)
SQUAT_2 = file("Front Squat", "squat-2")
TID = "11111111-1111-4111-8111-111111111111"
KEY = "22222222-2222-4222-8222-222222222222"
T0 = 1_790_000_000_000


def body(res):
    return (res.status_code, json.loads(res.body)) if hasattr(res, "status_code") else (200, res)


def edit(name="Squat", **fields):
    return body(x.exercise_edit(name, x.ExerciseEdit(set=fields)))


def names():
    return [e["name"] for e in main.exercises()["exercises"]]


def one(sql):
    with closing(main.db()) as conn:
        return conn.execute(sql).fetchone()


def log(exercise="Farmers Walk", start=T0, key=KEY, **more):
    e = {"workout": "Day", "start": start, "end": start + 1000, "exercise": exercise, "weight": 20, "distanceM": 40}
    return body(appsync.workout_put(key, appsync.WorkoutUpload(entries=[e], **more)))


def template(*exercises):
    return appsync.Template(
        name="Day",
        blocks=[{"type": "exercise", "exercises": [{"exercise": n, "sets": [{"reps": 5}]}]} for n in exercises],
    )


def update(*files):
    """The server starts with a new version of the files."""
    with closing(main.db()) as conn, conn:
        serve(conn, *files, new=False)


class Library(unittest.TestCase):
    def setUp(self):
        with closing(main.db()) as conn, conn:
            for t in ("sets", "workouts", "templates"):
                conn.execute(f"DELETE FROM {t}")
            serve(conn, SQUAT, WALK, SQUAT_2)


class Exercises(Library):
    def test_as_served(self):
        e = main.exercise("squat")
        self.assertEqual(
            (
                "Squat",
                STEPS,
                {"en": "Go deep.\n\nBrace."},
                ["Quads"],
                ["Quads"],
                20,
                ["Farmers Walk", "Front Squat"],
                False,
            ),
            tuple(e[k] for k in ("name", "steps", "comment", "muscles", "categories", "bar_kg", "similar", "custom")),
        )
        self.assertEqual(STEPS, main.exercises(q="back sq")["exercises"][0]["steps"])
        self.assertEqual(
            (["Forearms", "Back"], 2), tuple(main.exercise("Farmers Walk")[k] for k in ("muscles", "volume_factor"))
        )

    def test_every_muscle_has_one_group(self):
        ms = [m for g in exercise_library.GROUPS.values() for m in g]
        self.assertEqual(sorted(figure.REGIONS), sorted(ms))

    def test_edit_and_reset(self):
        self.assertEqual(200, edit(steps=["  One.  ", "", "Two\nlines."], comment="Mine.")[0])
        e = main.exercise("Squat")
        self.assertEqual((["One.", "Two lines."], {"en": "Mine."}), (e["steps"], e["comment"]))
        self.assertEqual({"steps": STEPS, "comment": "Go deep.\n\nBrace."}, e["edited"])
        x.exercise_edit("Squat", x.ExerciseEdit(reset=["steps"]))
        e = main.exercise("Squat")
        self.assertEqual((STEPS, {"comment"}), (e["steps"], set(e["edited"])))
        edit(comment="Go deep.\n\nBrace.")  # the same as the original: no edit
        self.assertNotIn("edited", main.exercise("Squat"))
        self.assertEqual((0,), one("SELECT COUNT(*) FROM exercise_edits"))

    def test_groups_and_volume_follow_an_edit(self):
        e = edit(primary_muscles=["Hamstrings", "Adductors", "Lats"], per_side=True, per_hand=True)[1]
        self.assertEqual((["Hamstrings", "Back"], 4), (e["muscles"], e["volume_factor"]))
        self.assertEqual({"primary_muscles": ["Quads"], "per_side": False, "per_hand": False}, e["edited"])
        self.assertEqual(["Mobility & Activation"], edit(type="mobility")[1]["categories"])

    def test_the_bar_follows_the_equipment(self):
        self.assertIsNone(edit(equipment="machine")[1]["bar_kg"])
        self.assertEqual({"equipment": "barbell"}, main.exercise("Squat")["edited"])
        self.assertEqual({"equipment": "barbell", "bar_kg": None}, edit(bar_kg=15)[1]["edited"])
        e = edit(equipment="barbell")[1]
        self.assertEqual((15, {"bar_kg": 20}), (e["bar_kg"], e["edited"]))
        self.assertEqual(20, edit("Front Squat", equipment="barbell")[1]["bar_kg"])

    def test_wrong_values(self):
        for bad in ("text", [1], ["a"] * 31, ["a" * 1001], None):
            self.assertEqual(422, edit(steps=bad)[0], bad)
        self.assertEqual(422, edit(description="old name")[0])
        self.assertEqual(422, edit(secondary_muscles=["Quads"])[0])
        self.assertEqual(STEPS, main.exercise("Squat")["steps"])

    def test_variant(self):
        status, v = body(x.exercise_variant("Squat", x.Variant(name="Slow Squat", set={"comment": "Slow."})))
        self.assertEqual(
            (201, STEPS, {"en": "Slow."}, "Squat", True, 20),
            (status, *(v[k] for k in ("steps", "comment", "variant_of", "custom", "bar_kg"))),
        )
        self.assertEqual(["Squat", "Farmers Walk", "Front Squat"], v["similar"])
        self.assertEqual(409, body(x.exercise_variant("Squat", x.Variant(name="slow squat")))[0])
        log("Slow Squat")
        self.assertEqual(409, body(x.exercise_delete("Slow Squat"))[0])
        appsync.workout_delete(KEY)
        self.assertEqual(200, body(x.exercise_delete("Slow Squat"))[0])
        self.assertNotIn("Slow Squat", names())
        self.assertEqual(422, body(x.exercise_delete("Squat"))[0])

    def test_one_made_in_the_app_without_a_server(self):
        eid, made = (
            "custom-0123456789ab",
            {"name": "Sled  Push", "fields": ["weight", "distanceM"], "equipment": "barbell"},
        )
        put = lambda eid=eid, **more: body(x.exercise_put(eid, x.Own(**{**made, **more})))
        status, e = put(primary_muscles=["Quads"], per_side=True, something_new=1)
        self.assertEqual(
            (200, eid, "Sled Push", True, ["weight", "distanceM"], True, 20),
            (status, *(e[k] for k in ("id", "name", "custom", "fields", "per_side", "bar_kg"))),
        )
        edit("Sled Push", per_side=False)
        self.assertEqual((200, False), (put()[0], main.exercise(eid)["per_side"]), "a retry changes nothing")
        self.assertEqual(409, put("custom-ffffffffffff")[0])
        self.assertEqual(409, put("custom-ffffffffffff", name="squat")[0])
        self.assertEqual(400, put("squat")[0])
        for bad in ({"fields": []}, {"primary_muscles": ["Nose"]}, {"name": " "}, {"type": "x"}):
            self.assertEqual(422, put("custom-ffffffffffff", **{"name": "Other", **bad})[0], bad)

    def test_not_suggested(self):
        update(SQUAT, {**SQUAT_2, "suggest": False}, WALK)
        with closing(main.db()) as conn:
            lib, hist, work, *_ = lucky._load(conn, 30)
            self.assertNotIn(
                "Front Squat", lucky._candidates(lib, {"Front Squat": {}, "Squat": {}}, work, set(), set())
            )
            self.assertIn("Squat", lucky._candidates(lib, {"Front Squat": {}, "Squat": {}}, work, set(), set()))

    def test_the_real_files(self):
        exercise_library.load()
        self.assertGreater(len(exercise_library.BUILTIN), 700)
        with closing(main.db()) as conn, conn:
            serve(conn, *list(exercise_library.BUILTIN.values()))
        rows = main.exercises()["exercises"]
        self.assertEqual(len(exercise_library.BUILTIN), len(rows))
        for e in rows:
            self.assertTrue(e["muscles"] and e["categories"], e["name"])
        for n in [lucky.ROWING]:
            self.assertIn(n, [e["name"] for e in rows])

    def test_a_file_that_cannot_be_read_is_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            for f, text in (
                ("squat.json", json.dumps(SQUAT)),
                ("broken.json", "{"),
                ("list.json", "[]"),
                ("README.md", "x"),
            ):
                with open(os.path.join(d, f), "w") as h:
                    h.write(text)
            exercise_library.load(d)
            self.assertEqual(["squat"], list(exercise_library.BUILTIN))
        with tempfile.TemporaryDirectory() as d, self.assertRaises(RuntimeError):
            exercise_library.load(d)


class NewVersions(Library):
    """The files changed, and the server starts."""

    NEW = {**WALK, "name": "Farmer's Walk"}

    def test_edits_survive(self):
        edit(comment="Mine.")
        update({**SQUAT, "steps": ["New."], "comment": "New."}, WALK, SQUAT_2)
        e = main.exercise("Squat")
        self.assertEqual((["New."], {"en": "Mine."}, {"comment": "New."}), (e["steps"], e["comment"], e["edited"]))

    def test_nothing_changes_without_a_change(self):
        log()
        before = [one(f"SELECT group_concat(changed_at || data) FROM {t}") for t in ("exercise_library",)] + [
            one("SELECT rev FROM templates")
        ]
        exercise_library.now_iso, was = lambda: "later", exercise_library.now_iso
        try:
            update(SQUAT, WALK, SQUAT_2)
        finally:
            exercise_library.now_iso = was
        self.assertEqual(
            before,
            [one("SELECT group_concat(changed_at || data) FROM exercise_library"), one("SELECT rev FROM templates")],
        )

    def test_a_new_name(self):
        appsync.template_put(TID, template("Squat", "Farmers Walk"))
        log("Squat", swaps=[{"from": "Farmers Walk", "to": "Squat", "keep": False}])
        log(start=T0 + 5000, key=KEY.replace("2", "3"), template_id=TID)
        x.exercise_variant("Farmers Walk", x.Variant(name="Heavy Walk"))
        rev = appsync.templates_list()["rev"]
        undo = appsync.template_get(TID)["can_undo"]
        update(SQUAT, self.NEW, SQUAT_2)

        self.assertEqual(["Farmer's Walk", "Front Squat", "Heavy Walk", "Squat"], names())
        e = main.exercise("Farmer's Walk")
        self.assertEqual(("walk", ["Farmers Walk"], 1), (e["id"], e["former_names"], e["logged_workouts"]))
        self.assertEqual("walk", main.exercise("farmers walk")["id"])
        self.assertEqual(["Farmer's Walk"], [w["exercises"] for w in appsync.workouts_list()["workouts"]][0])
        self.assertEqual("Farmer's Walk", appsync.workout_get(KEY)["swaps"][0]["from"])
        t = appsync.templates_list(since_rev=rev)["templates"][0]
        self.assertEqual(["Squat", "Farmer's Walk"], [b["exercises"][0]["exercise"] for b in t["blocks"]])
        self.assertEqual((True, True), (undo, t["can_undo"]))
        v = main.exercise("Heavy Walk")
        self.assertEqual(("Farmer's Walk", "Farmer's Walk"), (v["variant_of"], v["similar"][0]))
        self.assertIn("Farmer's Walk", main.exercise("Squat")["similar"])
        self.assertNotIn("Farmers Walk", one("SELECT group_concat(data) || group_concat(prev) FROM templates")[0])

    def test_an_app_with_the_old_name(self):
        """What it sends is taken as the new name, and sending a workout again changes nothing."""
        log()
        update(SQUAT, self.NEW, SQUAT_2)
        self.assertEqual((200, False), (log()[0], log()[1]["changed"]))
        t = appsync.template_put(TID, template("Farmers Walk"))
        self.assertEqual("Farmer's Walk", t["blocks"][0]["exercises"][0]["exercise"])
        self.assertEqual(
            201,
            log(
                "Farmers Walk",
                T0 + 5000,
                KEY.replace("2", "3"),
                template_id=TID,
                swaps=[{"from": "Squat", "to": "Farmers Walk", "keep": False}],
            )[0],
        )
        w = appsync.workout_get(KEY.replace("2", "3"))
        self.assertEqual((["Farmer's Walk"], "Farmer's Walk"), (w["exercises"], w["swaps"][0]["to"]))
        self.assertEqual(40, appsync.template_get(TID)["blocks"][0]["exercises"][0]["sets"][0]["distanceM"])
        self.assertEqual(2, len(appsync.exercise_history("Farmers Walk")["sessions"]))
        self.assertEqual("Farmer's Walk", lucky.swap_post(lucky.SwapRequest(exercise="Farmers Walk"))["exercise"])
        self.assertEqual("Farmer's Walk", tools.get_exercise_history("farmers walk")["exercise"])

    def test_two_names_change_places(self):
        log("Squat")
        log("Front Squat", T0 + 5000, KEY.replace("2", "3"))
        update({**SQUAT, "name": "Front Squat"}, WALK, {**SQUAT_2, "name": "Squat"})
        self.assertEqual([["Squat"], ["Front Squat"]], [w["exercises"] for w in appsync.workouts_list()["workouts"]])
        self.assertEqual("squat-2", main.exercise("Squat")["id"])

    def test_one_that_is_gone(self):
        log()
        update(SQUAT)
        self.assertEqual(["Farmers Walk", "Squat"], names())  # it is used: now one of your own
        e = main.exercise("walk")
        self.assertEqual((True, 1, 2), (e["custom"], e["logged_workouts"], e["volume_factor"]))
        update(SQUAT, WALK)  # and stays that when it is back
        self.assertEqual(["Farmers Walk", "Squat"], names())

    def test_another_id(self):
        log()
        edit("Farmers Walk", note="Mine")
        update(SQUAT, {**WALK, "id": "farmers-walk"}, SQUAT_2)
        e = main.exercise("walk")
        self.assertEqual(("farmers-walk", "Mine", False, []), (e["id"], e["note"], e["custom"], e["former_names"]))

    def test_your_own_name_goes_first(self):
        x.exercise_variant("Squat", x.Variant(name="Box Squat"))
        update(SQUAT, WALK, {**SQUAT_2, "name": "Box Squat"}, file("box squat", "box"))
        self.assertEqual(["Box Squat", "Farmers Walk", "Front Squat", "Squat"], names())
        self.assertTrue(main.exercise("Box Squat")["custom"])
        x.exercise_delete("Box Squat")
        self.assertEqual("squat-2", main.exercise("Box Squat")["id"])


if __name__ == "__main__":
    unittest.main()
