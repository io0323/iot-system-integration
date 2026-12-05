#!/bin/sh
# up.sh で起動したプロセスを止める（SIGTERM、10秒で終わらなければ SIGKILL）。
# 作品01 は相手が UART を閉じると終わるので、デバイス → gw-01 → socat の順に止める。
# gw-01 の履歴DB は logs/gw-01-history.db に写す。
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

PID_DIR=$RUN_DIR/pids
stop() {
  f=$PID_DIR/$1.pid
  [ -e "$f" ] || return 0
  pid=$(cat "$f")
  if kill -TERM "$pid" 2>/dev/null; then
    i=0
    while kill -0 "$pid" 2>/dev/null && [ $i -lt 100 ]; do
      sleep 0.1
      i=$((i + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
      log "$1 が止まらないので SIGKILL"
      kill -KILL "$pid" 2>/dev/null || true
    fi
  fi
  rm -f "$f"
  log "停止：$1"
}

for name in mcu-cpp-01 mcu-c-01 gw-01 socat; do
  stop "$name"
done
if [ -e "$RUN_DIR/gw/history.db" ]; then
  sqlite3 "$RUN_DIR/gw/history.db" ".backup '$LOG_DIR/gw-01-history.db'" || true
fi
