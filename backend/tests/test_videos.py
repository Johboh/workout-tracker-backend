"""Provided videos: the folder per exercise, reports. Run with test.sh."""

# First: it gives the server a database of its own.
from some_library import file, serve

# isort: split
import json
import os
import shutil
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import closing

import uvicorn

import exercise_library
import main
import videos

NAMES = ["Squat", "Cat/Cow", "Rowing (Machine)", "Devil’s Press", "Knees-to-Elbows", "Press Up", "Press-Up"]


def put(path, data=b"x"):
    p = os.path.join(videos.DIR, path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    videos._scan["at"] = None


class Answer:
    def __init__(self, status, content):
        self.status_code, self.content = status, content

    def json(self):
        return json.loads(self.content)


class Http:
    """The real server on a port of its own in this container, so the files are served too."""

    def __init__(self):
        self.server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=8123, log_level="warning"))
        threading.Thread(target=self.server.run, daemon=True).start()
        while not self.server.started:
            time.sleep(0.05)

    def ask(self, method, path, body=None):
        r = urllib.request.Request(
            "http://127.0.0.1:8123" + path,
            method=method,
            headers={"Content-Type": "application/json"},
            data=None if body is None else json.dumps(body).encode(),
        )
        try:
            with urllib.request.urlopen(r, timeout=10) as a:
                return Answer(a.status, a.read())
        except urllib.error.HTTPError as x:
            return Answer(x.code, x.read())

    def get(self, path):
        return self.ask("GET", path)

    def post(self, path, json):
        return self.ask("POST", path, json)

    def delete(self, path):
        return self.ask("DELETE", path)


class Videos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = Http()

    @classmethod
    def tearDownClass(cls):
        cls.http.server.should_exit = True

    def setUp(self):
        shutil.rmtree(videos.DIR)
        with closing(main.db()) as conn, conn:
            conn.execute("DELETE FROM video_reports")
            serve(
                conn, *(file(n, str(i)) for i, n in enumerate(NAMES)), file("Farmer's Walk", aliases=["Farmer's Carry"])
            )
        os.makedirs(videos.DIR)
        videos._scan["at"] = None

    def media(self, name):
        return next(e for e in self.http.get("/exercises").json()["exercises"] if e["name"] == name)["media"]

    def test_none_and_one(self):
        self.assertEqual([], self.media("Squat"))
        put("Squat/video.mp4", b"film")
        (m,) = self.media("Squat")
        self.assertEqual(("provided", "video", "video", 4), tuple(m[k] for k in ("source", "kind", "name", "bytes")))
        self.assertEqual(b"film", self.http.get(m["url"]).content)

    def test_variants_in_order_with_the_files_names(self):
        for f in ("Female.mp4", "Side view.webm", "Male.MP4", "Again.gif"):
            put("Squat/" + f)
        self.assertEqual(
            [("Again", "gif"), ("Male", "video"), ("Side view", "video"), ("Female", "video_woman")],
            [(m["name"], m["kind"]) for m in self.media("Squat")],
        )
        for m in self.media("Squat"):
            self.assertEqual(200, self.http.get(m["url"]).status_code, m)

    def test_folder_names(self):
        for folder, name in (
            ("Cat-Cow", "Cat/Cow"),
            ("rowing machine", "Rowing (Machine)"),
            ("Devil's Press", "Devil’s Press"),
            ("Knees to Elbows", "Knees-to-Elbows"),
            ("Press-Up", "Press-Up"),
        ):
            put(folder + "/v.mp4")
            self.assertEqual(1, len(self.media(name)), name)
        self.assertEqual([], self.media("Press Up"))  # Press-Up is the other's own name
        put("press_up/v.mp4")  # like both: neither's
        self.assertEqual(["press_up"], self.http.get("/videos").json()["unmatched_folders"])

    def test_folder_with_another_name_for_it(self):
        put("Farmers Carry/a.mp4")
        with closing(main.db()) as conn, conn:
            exercise_library.add_former(conn, "Farmer's Walk", "Heavy Walk")
        put("heavy-walk/b.mp4")
        self.assertEqual(["a", "b"], [m["name"] for m in self.media("Farmer's Walk")])

    def test_a_replaced_file_gets_a_new_address(self):
        put("Squat/v.mp4", b"one")
        a = self.media("Squat")[0]["url"]
        self.assertEqual(a, self.media("Squat")[0]["url"])
        put("Squat/v.mp4", b"other")
        b = self.media("Squat")[0]["url"]
        self.assertNotEqual(a, b)
        os.remove(os.path.join(videos.DIR, "Squat/v.mp4"))
        videos._scan["at"] = None
        self.assertEqual([], self.media("Squat"))

    def test_what_the_admin_sees(self):
        for f in ("Squat/v.mp4", "Squat/clip.mov", "Squat/.DS_Store", "Sqaut/v.mp4", "loose.mp4", "README.md"):
            put(f)
        put("Cat-Cow/empty.mp4", b"")
        os.symlink("/etc/passwd", os.path.join(videos.DIR, "Squat", "link.mp4"))
        videos._scan["at"] = None
        s = self.http.get("/videos").json()
        self.assertEqual(
            (len(NAMES) + 1, 1, ["Sqaut"], ["Cat-Cow/empty.mp4", "Squat/clip.mov", "Squat/link.mp4", "loose.mp4"]),
            (s["exercises"], s["with_video"], s["unmatched_folders"], sorted(s["ignored_files"])),
        )
        self.assertEqual(1, len(self.media("Squat")))

    def test_reports(self):
        put("Squat/v.mp4")
        url = self.media("Squat")[0]["url"]
        r = self.http.post("/exercises/Squat/video/report", json={"url": url, "comment": "A lunge"}).json()
        self.assertEqual((True, False, "Squat"), (r["reported"], r["hidden"], r["exercise"]))
        bare = self.http.post("/exercises/Squat/video/report", json={"comment": None})
        self.assertEqual(200, bare.status_code)
        self.assertEqual(
            [(None, None), (url, "A lunge")],
            [(x["url"], x["comment"]) for x in self.http.get("/videos").json()["reports"]],
        )
        self.assertEqual(200, self.http.delete(f"/videos/reports/{r['id']}").status_code)
        self.assertEqual(404, self.http.delete(f"/videos/reports/{r['id']}").status_code)
        self.assertEqual(1, len(self.http.get("/videos").json()["reports"]))
        self.assertEqual(404, self.http.post("/exercises/Nope/video/report", json={}).status_code)

    def test_no_folder_at_all(self):
        put("Squat/v.mp4")
        self.assertEqual(1, len(self.media("Squat")))
        shutil.rmtree(videos.DIR)
        videos._scan["at"] = None
        self.assertEqual([], self.media("Squat"))
        os.makedirs(videos.DIR)


if __name__ == "__main__":
    unittest.main()
