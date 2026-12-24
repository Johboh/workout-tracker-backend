"""YouTube links on exercises: the "youtube" field (video ids) set with PATCH /exercises/{key}.

Never embedded: a YouTube player loads Google's scripts and cookies each time the exercise is
looked at and can add to the viewer's watch history. Instead the server fetches each video's
title once (YouTube's oEmbed) and its thumbnail into /media/youtube/, so a client shows the link
as a card without contacting Google; only a tap on it opens YouTube (the app, or a browser tab).
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import datetime

_db = None
THUMB_DIR = os.path.join(os.getenv("DATA_DIR", "/data"), "media", "youtube")
MAX = 10  # links per exercise
_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


def init(db):
    global _db
    _db = db
    with closing(db()) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_videos (
            id         TEXT PRIMARY KEY,      -- YouTube's video id
            title      TEXT,                  -- null: oEmbed did not answer (fetched again on the next save)
            author     TEXT,                  -- the channel
            fetched_at TEXT NOT NULL)""")


def video_id(s):
    """The video id in a YouTube link (watch, youtu.be, shorts, embed, live) or a bare id, else None."""
    s = (s or "").strip()
    if _ID.fullmatch(s):
        return s
    u = urllib.parse.urlsplit(s if "://" in s else "https://" + s)
    host, parts = (u.hostname or "").lower(), [p for p in u.path.split("/") if p]
    if host == "youtu.be" and parts:
        cand = parts[0]
    elif host in _HOSTS and parts[:1] == ["watch"]:
        cand = (urllib.parse.parse_qs(u.query).get("v") or [""])[0]
    elif host in _HOSTS and len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
        cand = parts[1]
    else:
        return None
    return cand if _ID.fullmatch(cand) else None


def check(v):
    """The "youtube" field validated: a list of links or ids -> their ids (in order, no
    duplicates). Fetches what is not cached yet; raises ValueError for a video YouTube does not have."""
    if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
        raise ValueError("youtube must be a list of YouTube links")
    ids = []
    for x in v:
        vid = video_id(x)
        if not vid:
            raise ValueError(f"not a YouTube video link: {x[:200]}")
        if vid not in ids:
            ids.append(vid)
    if len(ids) > MAX:
        raise ValueError(f"at most {MAX} YouTube links per exercise")
    with closing(_db()) as conn:
        known = {i for (i,) in conn.execute("SELECT id FROM youtube_videos WHERE title IS NOT NULL")}
    for vid in ids:
        if vid not in known:
            _fetch(vid)
    return ids


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "workout-tracker"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _fetch(vid):
    """Title and channel (oEmbed) and the thumbnail of video vid, cached. A video that is gone
    raises ValueError; when YouTube cannot be reached the link is kept without a title."""
    watch = f"https://www.youtube.com/watch?v={vid}"
    title = author = None
    try:
        o = json.loads(_get("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(watch, safe="")))
        title, author = o.get("title"), o.get("author_name")
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            raise ValueError(f"YouTube has no video {vid}")
        # 401/403: private or not embeddable, still a video to link to
    except (OSError, ValueError):
        pass
    path = os.path.join(THUMB_DIR, vid + ".jpg")
    if not os.path.exists(path):
        try:
            img = _get(f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg")  # 320x180
            os.makedirs(THUMB_DIR, exist_ok=True)
            with open(path + ".part", "wb") as f:
                f.write(img)
            os.replace(path + ".part", path)
        except OSError:
            pass
    with closing(_db()) as conn, conn:
        conn.execute(
            "INSERT INTO youtube_videos (id, title, author, fetched_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET title = excluded.title, author = excluded.author, "
            "fetched_at = excluded.fetched_at",
            (vid, title, author, datetime.now().astimezone().isoformat(timespec="seconds")),
        )


def augment(conn, rows):
    """/exercises rows: "youtube" ids -> [{"id", "url", "title", "author", "thumb"}]
    (title/author null if unknown; thumb our copy's url or null)."""
    ids = {i for e in rows for i in e.get("youtube") or []}
    meta = {}
    if ids:
        q = f"SELECT id, title, author FROM youtube_videos WHERE id IN ({','.join('?' * len(ids))})"
        meta = {i: (t, a) for i, t, a in conn.execute(q, list(ids))}
    for e in rows:
        out = []
        for vid in e.get("youtube") or []:
            t, a = meta.get(vid, (None, None))
            thumb = f"/media/youtube/{vid}.jpg" if os.path.exists(os.path.join(THUMB_DIR, vid + ".jpg")) else None
            out.append(
                {"id": vid, "url": f"https://www.youtube.com/watch?v={vid}", "title": t, "author": a, "thumb": thumb}
            )
        e["youtube"] = out
    return rows
