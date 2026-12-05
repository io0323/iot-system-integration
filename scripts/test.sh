#!/bin/sh
# まとめて流す：環境（docker compose）→ ビルド → pytest（runner の中）。pytest の引数はそのまま渡す。
#   scripts/test.sh                       # 全シナリオ
#   scripts/test.sh tests/test_s1_startup.py -k boot
. "$(dirname "$0")/lib.sh"
in_runner "$0" "$@"
/work/scripts/build.sh
cd /work && exec uv run --frozen pytest "$@"
