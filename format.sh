#!/bin/sh
# Formats the code: ruff for Python, clang-format for JavaScript. With --check it changes nothing and
# only says what is not right, as on GitHub. Needs: pip install -r requirements-dev.txt
cd "$(dirname "$0")" || exit 1
js=$(find web/static demo -name '*.js' -not -path '*/vendor/*' -not -path '*/site/*')
if [ "$1" = --check ]; then
  ruff check . && ruff format --check . && clang-format --dry-run -Werror $js
else
  ruff format . && ruff check --fix . && ruff format . && clang-format -i $js
fi
