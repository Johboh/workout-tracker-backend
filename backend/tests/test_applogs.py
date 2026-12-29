"""The app's diagnostics log, sent to the server. Run with test.sh."""

# First: it gives the server a database of its own.
from some_library import file, serve  # noqa: F401

# isort: split
import io
import os
import unittest
import zipfile

from fastapi.testclient import TestClient

import applogs
import main


def zipped(text):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("log.txt", text)
    return b.getvalue()


class AppLogs(unittest.TestCase):
    def setUp(self):
        self.http = TestClient(main.app)
        for n in os.listdir(applogs.LOG_DIR) if os.path.isdir(applogs.LOG_DIR) else []:
            os.remove(os.path.join(applogs.LOG_DIR, n))

    def files(self):
        return sorted(os.listdir(applogs.LOG_DIR))

    def test_kept_as_it_came(self):
        body = zipped("0031 00ff")
        r = self.http.post("/app/logs", content=body)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["size"], len(body))
        self.assertEqual(self.files(), [r.json()["name"]])
        with open(os.path.join(applogs.LOG_DIR, r.json()["name"]), "rb") as f:
            self.assertEqual(f.read(), body)

    def test_only_the_last_are_kept(self):
        names = [self.http.post("/app/logs", content=zipped(str(n))).json()["name"] for n in range(applogs.KEEP + 3)]
        self.assertEqual(len(set(names)), len(names), "two in one second are two files")
        self.assertEqual(len(self.files()), applogs.KEEP)
        self.assertIn(names[-1], self.files())
        self.assertNotIn(names[0], self.files())

    def test_nothing_else_is_taken(self):
        self.assertEqual(self.http.post("/app/logs", content=b"hello").status_code, 422)
        self.assertEqual(self.http.post("/app/logs", content=b"").status_code, 422)
        was, applogs.MAX_BYTES = applogs.MAX_BYTES, 100
        try:
            self.assertEqual(self.http.post("/app/logs", content=zipped("x" * 200)).status_code, 413)
        finally:
            applogs.MAX_BYTES = was
        self.assertEqual(self.files(), [], "nothing is left of it")

    def test_not_handed_out(self):
        name = self.http.post("/app/logs", content=zipped("x")).json()["name"]
        self.assertEqual(self.http.get(f"/app/{name}").status_code, 404)
        self.assertEqual(self.http.get("/app/logs").status_code, 404)


if __name__ == "__main__":
    unittest.main()
