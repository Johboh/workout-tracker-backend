#!/usr/bin/env python3
"""Puts the exercises in one file, for the app: it has them inside, and without a server it looks on
GitHub for newer ones.

    python3 library/publish.py <folder>

writes
    exercises-1-<version>.json.gz   {"format", "version", "groups", "exercises"}: the files here as
                                    they are, with the names each exercise had before
                                    ("former_names", from git), and the muscle groups the muscles
                                    belong to
    latest-1.json                   {"format", "version", "file", "count", "bytes", "sha256"}

The 1 is the format. A change that an app of today cannot read needs a new number, and the files of
the old one have to go on being made for the apps that are out there.

The version is the time of the last commit that changed the exercises or the groups: a later one is
always higher, and the same exercises always give the same file.
"""

import ast
import gzip
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import check

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "backend" / "exercise_library.py"
FORMAT = 1
FILES = ":(glob)library/*.json"


def groups():
    """The server's GROUPS, read without running it."""
    for node in ast.parse(SERVER.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "GROUPS":
            return ast.literal_eval(node.value)
    sys.exit(f"There are no GROUPS in {SERVER}")


def git(*args):
    return subprocess.run(["git", *args], cwd=HERE.parent, check=True, capture_output=True, text=True).stdout


def version():
    return int(git("log", "-1", "--format=%ct", "--", FILES, "backend/exercise_library.py"))


def former_names(exercises):
    """{id: [the names it had in earlier commits]}, without names that an exercise has today."""
    today = {n.lower() for e in exercises for n in [e["name"], *e.get("aliases", [])]}
    found, eid = {}, None
    for line in git("log", "-p", "-U0", "--no-renames", "--format=", "--", FILES).splitlines():
        if line.startswith("--- "):
            eid = Path(line[4:]).stem
        elif m := re.fullmatch(r'-  "name": (".*"),?', line):
            name = json.loads(m[1])
            if name.lower() not in today and name not in found.setdefault(eid, []):
                found[eid].append(name)
    return found


def main(folder):
    if check.main():
        return 1
    v = version()
    exercises = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(HERE.glob("*.json"))]
    former = former_names(exercises)
    exercises = [{**e, "former_names": former[e["id"]]} if former.get(e["id"]) else e for e in exercises]
    whole = {"format": FORMAT, "version": v, "groups": groups(), "exercises": exercises}
    text = json.dumps(whole, ensure_ascii=False, separators=(",", ":")).encode()
    packed = gzip.compress(text, 9, mtime=0)
    name = f"exercises-{FORMAT}-{v}.json.gz"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(packed)
    latest = {
        "format": FORMAT,
        "version": v,
        "file": name,
        "count": len(exercises),
        "bytes": len(packed),
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    (folder / f"latest-{FORMAT}.json").write_text(json.dumps(latest, indent=1) + "\n", encoding="utf-8")
    print(f"{name}: {len(text)} bytes, {len(packed)} packed, sha256 {latest['sha256']}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
