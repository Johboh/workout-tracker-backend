"""Workout Tracker's REST API.

The workouts, templates and exercise library in a SQLite database: the Android app and the web page
read and write them here. api.txt (GET /doc) describes every address.

There is no login: whoever can reach the server can read and change everything (see the README).
"""

import functools
import json
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager, closing
from datetime import UTC, date, datetime, timedelta
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

import analytics
import applogs
import appsync
import body
import chat
import concept2
import exercise_edits
import exercise_library
import latest
import lucky
import mcp_tools
import releases
import transfer
import videos
import youtube
from version import VERSION

DATA_DIR = os.getenv("DATA_DIR", "/data")
DEFAULT_DAYS = 7
MEDIA_DIR = os.path.join(DATA_DIR, "media")  # exercise videos and GIFs
DB_PATH = os.path.join(DATA_DIR, "workout-tracker.db")

# CSV columns that are epoch milliseconds: an ISO copy is added as <name>_iso
EPOCH_MS_COLUMNS = ("start", "end", "checked")

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "api.txt"), encoding="utf-8") as f:
    DOC = f.read()


class GZipExceptChat:
    """Compress responses, except the chat stream (gzip would hold it back until the end). Also
    hands /mcp to the MCP server as is (a mounted app would redirect /mcp to /mcp/)."""

    def __init__(self, app):
        self.app, self.gzip = app, GZipMiddleware(app, minimum_size=1000)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            if scope["method"] == "GET":  # stateless: no server-to-client stream to open
                return await JSONResponse(
                    {"error": "POST MCP requests here (Streamable HTTP)"}, status_code=405, headers={"Allow": "POST"}
                )(scope, receive, send)
            scope = dict(scope, path="/mcp", raw_path=b"/mcp")
            return await mcp_tools.app(scope, receive, send)
        if scope["type"] == "http" and scope["path"] == "/chat":
            return await self.app(scope, receive, send)
        return await self.gzip(scope, receive, send)


@asynccontextmanager
async def lifespan(_app):
    async with mcp_tools.lifespan_context():
        yield


app = FastAPI(title="Workout Tracker API", version=VERSION, lifespan=lifespan)
app.add_middleware(GZipExceptChat)


def ms_to_iso(ms):
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone().isoformat(timespec="seconds")


# ---------- database ----------


def db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with closing(db()) as conn, conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS workouts (
                start       INTEGER PRIMARY KEY,  -- workout start, epoch ms: the identifier
                name        TEXT,
                end         INTEGER,
                hash        TEXT NOT NULL,        -- of all its sets, to detect changes
                updated_at  TEXT NOT NULL,
                source      TEXT NOT NULL,        -- "app", "import" or "concept2"
                client_id   TEXT NOT NULL UNIQUE, -- the id to edit and delete it by, made by the app or the import
                template_id TEXT,                 -- the template it was started from
                swaps       TEXT,                 -- JSON [{from, to, keep}]: exercises swapped in it
                import_id   INTEGER               -- the import it came with
            );
            CREATE TABLE IF NOT EXISTS sets (
                workout_start INTEGER NOT NULL REFERENCES workouts(start) ON DELETE CASCADE,
                idx           INTEGER NOT NULL,   -- order within the workout, as exported
                data          TEXT NOT NULL,      -- the entry as JSON
                PRIMARY KEY (workout_start, idx)
            );
            CREATE TABLE IF NOT EXISTS server (
                id TEXT NOT NULL    -- made once: tells the app whether it is the same data at another address
            );
        """)
        if not conn.execute("SELECT 1 FROM server").fetchone():
            conn.execute("INSERT INTO server (id) VALUES (?)", (str(uuid.uuid4()),))


@functools.cache
def server_id():
    with closing(db()) as conn:
        return conn.execute("SELECT id FROM server").fetchone()[0]


def catalog_rows(conn, only=None):
    """The exercise library for /exercises. only: the id of one exercise."""
    logged = dict(
        conn.execute("SELECT json_extract(data, '$.exercise'), COUNT(DISTINCT workout_start) FROM sets GROUP BY 1")
    )
    fields = appsync.logged_fields(conn)
    rows = []
    for (d,) in conn.execute(
        "SELECT data FROM exercise_library WHERE id = ? OR ? IS NULL ORDER BY name COLLATE NOCASE", (only, only)
    ):
        e = json.loads(d)
        last = fields.get(e["name"])
        if last is not None and appsync.HEART_RATE in e["fields"] and appsync.HEART_RATE not in last:
            last = last + [appsync.HEART_RATE]
        e.update(
            logged_workouts=logged.get(e["name"], 0),
            logged_fields=last,
            volume_factor=analytics.volume_factor(e["name"]),
        )
        rows.append(e)
    videos.augment(rows, conn)
    return youtube.augment(conn, exercise_edits.decorate(rows, conn))


# ---------- endpoints ----------

init_db()
chat.init(db)
appsync.init(db)
body.init(db)
lucky.init(db)
videos.init(db)
youtube.init(db)
latest.init(db)
with closing(db()) as c, c:
    exercise_library.load()
    exercise_library.init(c)
exercise_edits.init(db, lambda key: exercise(key))
transfer.init(db)
concept2.init(db)
app.include_router(exercise_edits.router)  # before main's /exercises/{key}
app.include_router(latest.router)  # before appsync's /workouts/{key}
app.include_router(appsync.router)
app.include_router(body.router)
app.include_router(lucky.router)
app.include_router(videos.router)
app.include_router(releases.router)
app.include_router(applogs.router)
app.include_router(transfer.router)
app.include_router(concept2.router)
app.include_router(chat.router)
os.makedirs(MEDIA_DIR, exist_ok=True)
app.mount("/media", StaticFiles(directory=MEDIA_DIR), name="media")


def _exercise_filter(rows, type, category, q):
    if type:
        rows = [r for r in rows if r["type"] == type.lower()]
    if category:
        rows = [r for r in rows if category.lower() in (c.lower() for c in r["categories"])]
    if q:
        rows = [r for r in rows if any(q.lower() in n.lower() for n in (r["name"], *r["aliases"]))]
    return rows


@app.get("/exercises")
def exercises(type: Optional[str] = None, category: Optional[str] = None, q: Optional[str] = None):
    with closing(db()) as conn:
        rows = _exercise_filter(catalog_rows(conn), type, category, q)
    return {"count": len(rows), "exercises": rows}


@app.get("/exercises/{key:path}")
def exercise(key: str):
    """One exercise, by id or name (now or before)."""
    with closing(db()) as conn:
        found = exercise_library.find(conn, key)
        if not found:
            return JSONResponse({"error": "no such exercise"}, status_code=404)
        return catalog_rows(conn, found[0])[0]


def local_midnight_ms(d):
    return int(datetime(d.year, d.month, d.day).astimezone().timestamp() * 1000)


def resolve_range(start_date, end_date, days, all):
    """-> (start, end) dates, both None for all; raises ValueError on bad input."""
    if all:
        return None, None
    end = end_date or date.today()
    if start_date:
        start = start_date
    elif days < 1:
        raise ValueError("days must be at least 1")
    else:
        start = end - timedelta(days=days - 1)
    if start > end:
        raise ValueError("start_date is after end_date")
    return start, end


@app.get("/data")
def entries(
    start_date: Optional[date] = None, end_date: Optional[date] = None, days: int = DEFAULT_DAYS, all: bool = False
):
    try:
        start, end = resolve_range(start_date, end_date, days, all)
    except ValueError as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)
    lo, hi = (-(2**62), 2**62) if all else (local_midnight_ms(start), local_midnight_ms(end + timedelta(days=1)))
    with closing(db()) as conn:
        rows = conn.execute(
            "SELECT workout_start, data FROM sets "
            "WHERE workout_start >= ? AND workout_start < ? "
            "ORDER BY workout_start, idx",
            (lo, hi),
        ).fetchall()
        swaps = {
            st: {x["to"]: x for x in json.loads(sw)}
            for st, sw in conn.execute(
                "SELECT start, swaps FROM workouts WHERE swaps IS NOT NULL AND start >= ? AND start < ?", (lo, hi)
            )
        }
    out = []
    for ws, data in rows:
        e = json.loads(data)
        sw = swaps.get(ws, {}).get(e.get("exercise"))
        if sw:  # done instead of a template exercise (Swap exercise)
            e["swappedFrom"], e["swapKept"] = sw["from"], sw["keep"]
        for col in EPOCH_MS_COLUMNS:
            if isinstance(e.get(col), int):
                e[f"{col}_iso"] = ms_to_iso(e[col])
        out.append(e)
    factors = {n: analytics.volume_factor(n) for n in {e.get("exercise") for e in out} if n}
    return {
        "success": True,
        "start_date": start and start.isoformat(),
        "end_date": end and end.isoformat(),
        "workouts": len({w for w, _ in rows}),
        "entries": out,
        "volume_factors": {n: f for n, f in sorted(factors.items()) if f != 1},
        "error": None,
    }


@app.get("/stats")
def stats(
    start_date: Optional[date] = None, end_date: Optional[date] = None, days: int = DEFAULT_DAYS, all: bool = False
):
    try:
        start, end = resolve_range(start_date, end_date, days, all)
    except ValueError as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)
    with closing(db()) as conn:
        return dict(analytics.stats(conn, start, end), success=True, error=None)


@app.get("/doc", response_class=PlainTextResponse)
def doc():
    return DOC


@app.get("/", response_class=PlainTextResponse, include_in_schema=False)
def root():
    return f"Workout Tracker backend {VERSION}. /doc describes the API; the web page is a container of its own."


@app.get("/health")
def health():
    """Is the server there, and what can it do? Cheap: the app asks often."""
    return {
        "ok": True,
        "time": appsync.now_iso(),
        "version": VERSION,
        "id": server_id(),
        "features": {"chat": chat.enabled()},
    }
