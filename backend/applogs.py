"""The diagnostics log of the Workout Tracker app, when its user turned it on and sends it: kept as a zip file in
DATA_DIR/logs, to be read there. It says what the app and the phone did, to find out why something went wrong.
The API only takes logs, it does not hand them out."""

import os
import re
import tempfile
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()

LOG_DIR = os.path.join(os.getenv("DATA_DIR", "/data"), "logs")
NAME = re.compile(r"^\d{8}-\d{6}-\d{3}(-\d+)?\.zip$")
MAX_BYTES = 20_000_000  # the app keeps up to 10 MB of text, which is about 1 MB zipped
KEEP = 20


def _new_name():
    """By the server's clock, so the newest is the last one; never a name that is there already."""
    at = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    names = [f"{at}.zip"] + [f"{at}-{n}.zip" for n in range(2, 1000)]
    return next(n for n in names if not os.path.exists(os.path.join(LOG_DIR, n)))


def _clean_up():
    mine = [n for n in os.listdir(LOG_DIR) if NAME.match(n)]
    for name in sorted(mine, key=lambda n: os.path.getmtime(os.path.join(LOG_DIR, n)))[:-KEEP]:
        os.remove(os.path.join(LOG_DIR, name))


@router.post("/app/logs")
async def take_log(request: Request):
    """Keeps the body, a zip file, and returns {"name", "size"}. The last 20 are kept."""
    os.makedirs(LOG_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=LOG_DIR, suffix=".part")
    try:
        size, start = 0, b""
        with os.fdopen(fd, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BYTES:
                    return JSONResponse({"error": "too large for a log"}, status_code=413)
                if len(start) < 4:
                    start = (start + chunk)[:4]
                f.write(chunk)
        if start != b"PK\x03\x04":
            return JSONResponse({"error": "not a zip file"}, status_code=422)
        os.chmod(path, 0o644)
        name = _new_name()
        os.rename(path, os.path.join(LOG_DIR, name))
        _clean_up()
        return {"name": name, "size": size}
    finally:
        if os.path.exists(path):
            os.remove(path)
