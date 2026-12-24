"""Exercise videos: files the server's admin puts in a folder per exercise.

<data>/media/provided/<exercise name>/<any name>.mp4 (or .webm, .m4v, .gif). A new, changed or removed
file shows within SCAN_EVERY seconds; no restart. Several files in a folder are the exercise's
variants, named after the files ("Male", "Female", "Side view"). The folder's name is the
exercise's, in any case and punctuation ("Cat-Cow" for Cat/Cow), or another name it has or had:
match() below.

The videos themselves are never in git or in the server's image: whoever runs the server provides
their own. YouTube links are apart from this (youtube.py).
"""

import os
import re
import threading
import time
import unicodedata
import urllib.parse
from contextlib import closing
from datetime import datetime
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import exercise_library

router = APIRouter()
_db = None

SOURCE = "provided"
DIR = os.path.join(os.getenv("DATA_DIR", "/data"), "media", SOURCE)
KIND = {".mp4": "video", ".m4v": "video", ".webm": "video", ".gif": "gif"}
README = "README.md"  # how to add videos, in the repository's data folder
SCAN_EVERY = 10  # seconds a look at the folder is good for
_scan = {"at": None, "folders": {}, "ignored": []}
_lock = threading.Lock()


def init(db):
    global _db
    _db = db
    os.makedirs(DIR, exist_ok=True)
    with closing(db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS video_reports (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            exercise   TEXT NOT NULL,
            url        TEXT,            -- the video that was shown
            comment    TEXT,
            created_at TEXT NOT NULL)""")


# ---------- the folder ----------


def _key(name):
    """The name without case, accents and punctuation: "Cat/Cow" and "cat-cow" are the same."""
    s = unicodedata.normalize("NFKD", name).lower().replace("'", "").replace("’", "")
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in s if not unicodedata.combining(c))))


def _look():
    """({folder: [media entry]}, [files that are not shown: another type, empty, or not in an
    exercise's folder]). Hidden files (.DS_Store), READMEs and links are passed over."""
    folders, ignored = {}, []
    if not os.path.isdir(DIR):
        return folders, ignored
    with os.scandir(DIR) as top:
        for d in sorted(top, key=lambda x: x.name):
            if d.name.startswith(".") or d.name == README:
                continue
            if not d.is_dir(follow_symlinks=False):
                ignored.append(d.name)
                continue
            found = []
            with os.scandir(d.path) as inside:
                for f in inside:
                    if f.name.startswith(".") or f.name == README:
                        continue
                    name, ext = os.path.splitext(f.name)
                    st = f.stat(follow_symlinks=False)
                    kind = KIND.get(ext.lower())
                    if not kind or not f.is_file(follow_symlinks=False) or not st.st_size:
                        ignored.append(f"{d.name}/{f.name}")
                        continue
                    woman = name.lower() == "female"
                    # v: a file that is replaced gets a new address, so no client shows its old copy.
                    url = f"/media/{SOURCE}/{urllib.parse.quote(d.name)}/{urllib.parse.quote(f.name)}?v={st.st_mtime_ns // 10**6:x}-{st.st_size:x}"
                    found.append(
                        (
                            (woman, name.lower(), ext.lower()),
                            {
                                "source": SOURCE,
                                "kind": kind + ("_woman" if woman else ""),
                                "name": name,
                                "url": url,
                                "bytes": st.st_size,
                            },
                        )
                    )
            folders[d.name] = [m for _, m in sorted(found, key=lambda x: x[0])]
    return folders, ignored


def _folders():
    with _lock:
        now = time.monotonic()
        if _scan["at"] is None or now - _scan["at"] >= SCAN_EVERY:
            try:
                _scan["folders"], _scan["ignored"] = _look()
            except OSError as x:  # a folder removed while it was read: the next look has it
                print(f"videos: could not read {DIR}: {x}", flush=True)
            _scan["at"] = now
        return _scan["folders"], _scan["ignored"]


def match(conn):
    """{folder: exercise or None}. The exact name goes before one that is only alike, that before
    another name for it (an alias, the name it had before), and a folder that is like two
    exercises is neither's."""
    exact, alike, other = {n for (n,) in conn.execute("SELECT name FROM exercise_library")}, {}, {}
    for n in exact:
        alike.setdefault(_key(n), set()).add(n)
    for o, n in exercise_library.other_names(conn).items():
        other.setdefault(_key(o), set()).add(n)
    out = {}
    for f in _folders()[0]:
        like = alike.get(_key(f)) or other.get(_key(f), ())
        out[f] = f if f in exact else next(iter(like)) if len(like) == 1 else None
    return out


def augment(rows, conn):
    """Sets "media" of /exercises rows."""
    folders = _folders()[0]
    media = {}
    for f, name in match(conn).items():
        if name:
            media.setdefault(name, []).extend(folders[f])
    for e in rows:
        e["media"] = [dict(m) for m in media.get(e["name"], ())]
    return rows


# ---------- endpoints ----------


class Report(BaseModel):
    url: Optional[str] = Field(None, max_length=1000)
    comment: Optional[str] = Field(None, max_length=500)


@router.post("/exercises/{key:path}/video/report")
def report_video(key: str, r: Report):
    """The user says that this exercise's video shows another exercise: a list for the admin."""
    with closing(_db()) as conn, conn:
        row = exercise_library.find(conn, key)
        if not row:
            return JSONResponse({"error": "no such exercise"}, status_code=404)
        cur = conn.execute(
            "INSERT INTO video_reports (exercise, url, comment, created_at) VALUES (?, ?, ?, ?)",
            (row[1], r.url, r.comment, datetime.now().astimezone().isoformat(timespec="seconds")),
        )
    return {"reported": True, "id": cur.lastrowid, "exercise": row[1], "hidden": False}


@router.get("/videos")
def status():
    """What the admin needs to know: the folders no exercise has, the files not shown, the reports."""
    folders, ignored = _folders()
    with closing(_db()) as conn:
        total = conn.execute("SELECT COUNT(*) FROM exercise_library").fetchone()[0]
        to = match(conn)
        reports = [
            dict(zip(("id", "exercise", "url", "comment", "created_at"), r))
            for r in conn.execute("SELECT id, exercise, url, comment, created_at FROM video_reports ORDER BY id DESC")
        ]
    return {
        "exercises": total,
        "with_video": len({to[f] for f, m in folders.items() if m and to[f]}),
        "unmatched_folders": [f for f in folders if not to[f]],
        "ignored_files": ignored,
        "reports": reports,
    }


@router.delete("/videos/reports/{rid}")
def report_done(rid: int):
    """Takes a report off the list: the video is right, or was replaced."""
    with closing(_db()) as conn, conn:
        n = conn.execute("DELETE FROM video_reports WHERE id = ?", (rid,)).rowcount
    return {"deleted": True, "id": rid} if n else JSONResponse({"error": "no such report"}, status_code=404)
