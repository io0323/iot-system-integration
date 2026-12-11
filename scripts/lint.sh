#!/bin/sh
# テストのコード（tests/）に ruff をかける（runner コンテナの中。ruff は pyproject.toml の dev の依存）。
# ruff check（引数はそのまま渡す）と ruff format --check（整形されていなければ失敗）。
. "$(dirname "$0")/lib.sh"
in_runner "$0" "$@"
cd /work && uv sync --frozen
"$PY" -m ruff check tests "$@"
exec "$PY" -m ruff format --check tests
