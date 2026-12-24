"""In-app updates for the Workout Tracker app: the latest release APK, put here by the app
repo's tools/publish-release.sh (into DATA_DIR/app, with latest.json describing it). The app asks
on start and installs a newer one; its own checks (SHA-256, package, signing key, version) decide
whether the file is fit to install."""

import json
import os
import re
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

router = APIRouter()

APP_DIR = os.path.join(os.getenv("DATA_DIR", "/data"), "app")
APK_NAME = re.compile(r"^[A-Za-z0-9._-]+\.apk$")


def _latest():
    try:
        with open(os.path.join(APP_DIR, "latest.json")) as f:
            r = json.load(f)
    except (OSError, ValueError):
        return None
    if not APK_NAME.match(str(r.get("file", ""))) or not os.path.isfile(os.path.join(APP_DIR, r["file"])):
        return None
    return r


def _notes():
    """[{"version_code", "note"}] from notes.json (published with the release), oldest first."""
    try:
        with open(os.path.join(APP_DIR, "notes.json")) as f:
            notes = json.load(f)
        return [n for n in notes if isinstance(n.get("version_code"), int) and isinstance(n.get("note"), str)]
    except (OSError, ValueError, AttributeError):
        return []


@router.get("/app/latest")
def app_latest(since: Optional[int] = None):
    """The latest published release of the app: {"package", "version_code", "version_name",
    "size", "sha256", "url", "published_at", "changes"}; 404 when none is published. changes:
    with since (the installed version code), what changed after it up to this release, newest
    first: [{"version_code", "note"}] (at most 30); [] without since."""
    r = _latest()
    if not r:
        return JSONResponse({"error": "no release published"}, status_code=404)
    changes = []
    if since is not None:
        changes = [n for n in _notes() if since < n["version_code"] <= r["version_code"]][::-1][:30]
    return {
        "package": r.get("package"),
        "version_code": r["version_code"],
        "version_name": r["version_name"],
        "size": r["size"],
        "sha256": r["sha256"],
        "url": f"/app/{r['file']}",
        "published_at": r.get("published_at"),
        "changes": changes,
    }


@router.get("/app/{name}")
def app_file(name: str):
    """A published APK (the url of /app/latest)."""
    path = os.path.join(APP_DIR, name)
    if not APK_NAME.match(name) or not os.path.isfile(path):
        return JSONResponse({"error": "no such file"}, status_code=404)
    return FileResponse(
        path, media_type="application/vnd.android.package-archive", filename=name, headers={"Cache-Control": "no-cache"}
    )
