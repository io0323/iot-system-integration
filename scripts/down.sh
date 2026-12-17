#!/bin/sh
# up.sh で起動したプロセスを止める（SIGTERM、10秒で終わらなければ SIGKILL）。
# app-01（作品04）→ デバイス → gw-01 → 中継の順に止める。gw-01 の履歴DB は logs/gw-01-history.db に写す。
#   scripts/down.sh          プロセスだけ止める
#   scripts/down.sh --all    さらに docker compose down（ホストから呼んだとき）
. "$(dirname "$0")/lib.sh"
if [ "${IOTSI_IN_CONTAINER:-}" != 1 ]; then
  if compose ps --status running -q runner 2>/dev/null | grep -q .; then
    compose exec -T runner /work/scripts/down.sh
  fi
  if [ "${1:-}" = "--all" ]; then
    compose down
  fi
  exit 0
fi

for name in app-01 mcu-cpp-01 mcu-c-01 gw-01 relay; do
  /work/scripts/proc.sh stop "$name"
done
if [ -e "$RUN_DIR/gw/history.db" ]; then
  sqlite3 "$RUN_DIR/gw/history.db" ".backup '$LOG_DIR/gw-01-history.db'" || true
fi
