#!/bin/sh
# Builds the example page (demo/site) in the backend's image. To look at it afterwards:
#   python3 -m http.server -d demo/site 8090     and open http://localhost:8090
cd "$(dirname "$0")/.." || exit 1
docker build -q -t local/workout-tracker-backend -f backend/Dockerfile . >/dev/null || exit 1
mkdir -p demo/site
docker run --rm --network none --user "$(id -u):$(id -g)" -e DATA_DIR=/tmp -v "$PWD":/repo -w /repo \
  local/workout-tracker-backend python demo/build.py
