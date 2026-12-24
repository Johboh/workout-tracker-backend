#!/bin/sh
# Runs the tests in the backend's image, on a database of their own and without a network.
# Names as arguments run only those: ./test.sh test_chat.Chat.test_claude
cd "$(dirname "$0")/.." || exit 1
docker build -q -t local/workout-tracker-backend -f backend/Dockerfile . >/dev/null || exit 1
docker run --rm --network none -v "$PWD/backend":/srv/backend:ro -v "$PWD/library":/srv/library:ro \
  -w /srv/backend/tests local/workout-tracker-backend python -m unittest "${@:-discover}"
