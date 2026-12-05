#!/bin/sh
# テストのコード（tests/）に ruff をかける（runner コンテナの中。ruff は pyproject.toml の dev の依存）。
. "$(dirname "$0")/lib.sh"
in_runner "$0" "$@"
cd /work && uv sync --frozen && exec "$PY" -m ruff check tests "$@"
