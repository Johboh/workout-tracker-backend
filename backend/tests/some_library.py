"""To be imported before the server's modules: a folder of the tests' own for its data, never the
real one. And a small exercise library for them, instead of the files in library/."""

import os
import sys
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="workout-tracker-test-")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import exercise_library  # noqa: E402


def file(name, eid=None, **more):
    """A built-in exercise, as in its file."""
    return {
        "id": eid or name,
        "name": name,
        "type": "strength",
        "equipment": None,
        "primary_muscles": ["Quads"],
        "secondary_muscles": [],
        "fields": ["weight", "reps"],
        "per_side": False,
        "per_hand": False,
        "similar": [],
        "steps": ["Do it."],
        "comment": "Good.",
        **more,
    }


def serve(conn, *files, new=True):
    """These files from now on. new: a new database; else what the server has done stays."""
    if new:
        for t in ("exercise_library", "own_exercises", "exercise_edits", "former_names"):
            conn.execute(f"DELETE FROM {t}")
    exercise_library.BUILTIN.clear()
    exercise_library.BUILTIN.update({e["id"]: e for e in files})
    exercise_library.fill(conn)
