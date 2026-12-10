#!/bin/sh
# まとめて流す：versions.lock.md と submodule の確認 → 環境（docker compose）→ ビルド → pytest（runner の中）。pytest の引数はそのまま渡す。
#   scripts/test.sh                       # 全シナリオ
#   scripts/test.sh tests/test_s1_startup.py -k boot
. "$(dirname "$0")/lib.sh"
# 最初に versions.lock.md と submodule（作品の中のものも含む）が一致するかを確かめ、違えば止める（ホストで。git を使う）
if [ "${IOTSI_IN_CONTAINER:-}" != 1 ]; then
  "$IOTSI_ROOT/scripts/submodules.sh" check
fi
in_runner "$0" "$@"
/work/scripts/build.sh
cd /work && exec uv run --frozen pytest "$@"
