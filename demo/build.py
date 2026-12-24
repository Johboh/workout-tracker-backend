"""Builds the example page: the real web page, with made-up training and the backend's answers saved as
files, so it can be shown where no backend can run (GitHub Pages). Nothing can be changed on it.

    pip install -r backend/requirements.txt
    python demo/build.py        writes demo/site/
or in the backend's image, see build.sh.

How it works: a service worker (sw.js) answers the page's requests from the files written here."""

import json
import logging
import os
import re
import shutil
import sys
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SITE = HERE / "site"

# A database of its own, never the real one. Before the backend is imported.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="workout-tracker-example-")
os.environ["AI_PROVIDER"] = "none"
os.environ["TZ"] = "UTC"
sys.path[:0] = [str(ROOT / "backend"), str(HERE)]

from fastapi.testclient import TestClient  # noqa: E402

import body  # noqa: E402
import main  # noqa: E402
import training  # noqa: E402

LUCKY_COUNTS = (3, 4, 5, 6)
LUCKY_VARIANTS = 4


def get(client, path, status=200):
    r = client.get(path)
    if r.status_code != status:
        sys.exit(f"GET {path}: HTTP {r.status_code} {r.text[:300]}")
    return r.json()


def fill(client, today):
    """The made-up workouts and the templates they were done from."""
    done = training.workouts(today)
    ids = {}
    for i, name in enumerate(training.NOTES, 1):
        entries = next(e for _, n, e in reversed(done) if n == name)
        blocks = main.appsync.entries_to_blocks(entries)
        if blocks[0]["exercises"][0]["exercise"] == training.ROWING and len(blocks) > 1:
            blocks = blocks[1:]  # the short row before lifting is not part of the plan
        ids[name] = f"00000000-0000-4000-8000-{i:012}"
        t = {"name": name, "blocks": blocks}
        if training.NOTES[name]:
            t["note"] = training.NOTES[name]
        r = client.put(f"/templates/{ids[name]}", json=t)
        if r.status_code >= 300:
            sys.exit(f"template {name}: {r.text[:300]}")
    for cid, name, entries in done:
        r = client.put(f"/workouts/{cid}", json={"entries": entries, "template_id": ids[name]})
        if r.status_code != 201:
            sys.exit(f"workout {name}: {r.text[:300]}")
    return done, ids


def ranges(today, first):
    """(first day, last day) of every period the page can ask for: its choices, and the months a click in
    the calendar goes to."""
    out = [(today - timedelta(days=n - 1), today) for n in (7, 14, 30, 90, 365)]
    out += [(date(today.year, 1, 1), today), (first, today)]
    month = first.replace(day=1)
    while month <= today:
        after = (month + timedelta(days=32)).replace(day=1)
        out.append((month, after - timedelta(days=1)))
        month = after
    return out


def answers(client, today):
    done, ids = fill(client, today)
    out = {}

    def keep(path):
        out[path] = get(client, path)
        return out[path]

    for path in ("/chat/config", "/chats", "/exercises/options", "/imports", "/videos", "/templates"):
        keep(path)
    for start, end in ranges(today, date.fromtimestamp(done[0][2][0]["start"] / 1000)):
        keep(f"/stats?start_date={start}&end_date={end}")
        keep(f"/body/period?start_date={start}&end_date={end}")
    keep("/templates/from-history")
    for _, _, entries in done:
        start = entries[0]["start"]
        keep(f"/templates/from-history?start={start}")
        keep(f"/workouts/{start}/muscles")
    for t in ids.values():
        keep(f"/templates/{t}/muscles")
    for name in sorted({e["exercise"] for _, _, entries in done for e in entries}):
        path = f"/exercises/history?name={quote(name, safe='')}"
        out[path] = get(client, f"{path}&limit=5")

    lucky = []
    for count in LUCKY_COUNTS:
        for familiarity in range(0, 101, 20):
            for seed in range(LUCKY_VARIANTS):
                r = client.post("/lucky", json={"count": count, "familiarity": familiarity, "seed": seed})
                lucky.append(r.json())
    return {"answers": out, "lucky": lucky}


def write(name, value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    (SITE / name).write_text(text, encoding="utf-8")


def page(stamp, today):
    """The web page's own index.html, with the example's script first and addresses that work in a subfolder."""
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    html = re.sub(r'(src|href)="/static/([^"]+)"', rf'\1="static/\2?v={stamp}"', html)
    mark = '  <meta charset="utf-8">\n'
    if mark not in html:
        sys.exit("web/index.html: no charset line to put the example's script after")
    script = f'  <script src="demo.js?v={stamp}" data-today="{today}"></script>\n'
    return html.replace(mark, mark + script, 1)


def build():
    logging.disable(logging.INFO)  # a line per request
    now = datetime.now(UTC)
    today, stamp = now.date(), now.strftime("%Y%m%d%H%M%S")
    shutil.rmtree(SITE, ignore_errors=True)
    shutil.copytree(ROOT / "web" / "static", SITE / "static")
    with TestClient(main.app) as client:
        write("answers.json", answers(client, today))
        write("data.json", get(client, "/data?all=true"))
        write("exercises.json", get(client, "/exercises"))
    write("body.json", {"shapes": body._SHAPES, "regions": body.REGIONS, "themes": body.THEMES})
    (SITE / "page.html").write_text(page(stamp, today), encoding="utf-8")
    shutil.copy(HERE / "index.html", SITE)
    shutil.copy(HERE / "demo.js", SITE)
    worker = (HERE / "sw.js").read_text(encoding="utf-8")
    (SITE / "sw.js").write_text(worker.replace("__VERSION__", stamp), encoding="utf-8")
    (SITE / ".nojekyll").touch()
    size = sum(f.stat().st_size for f in SITE.rglob("*") if f.is_file())
    print(f"{SITE}: {size / 1e6:.1f} MB")


if __name__ == "__main__":
    build()
