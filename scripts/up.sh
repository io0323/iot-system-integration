#!/bin/sh
# 3作品のホスト版を起動する（runner コンテナの中。ホストから呼んでもコンテナで動く）。
#   1. 前回の retain の state を消す（受信側が「前回の online」を今回のものと取り違えないように）
#   2. socat で仮想シリアルの対を作る：/tmp/iotsi/uart-mcu（作品01）⇔ /tmp/iotsi/uart-gw（作品03）
#   3. gw-01（作品03）→ MQTT 接続と UART を開くのを待つ
#   4. mcu-c-01（作品01）：起動直後の STATE → BOOT を gw-01 が受けられるよう、gw-01 が UART を開いた後に起動
#   5. mcu-cpp-01（作品02）
# ログは logs/ に残す（gw-01.log、mcu-c-01.log・.jsonl、mcu-cpp-01.log・.jsonl、socat.log）。止めるのは scripts/down.sh。
. "$(dirname "$0")/lib.sh"
in_runner "$0" "$@"

PID_DIR=$RUN_DIR/pids
mkdir -p "$PID_DIR" "$RUN_DIR/gw" "$LOG_DIR"
for f in "$PID_DIR"/*.pid; do
  [ -e "$f" ] || continue
  if kill -0 "$(cat "$f")" 2>/dev/null; then
    log "すでに動いている（$(basename "$f" .pid)）。先に scripts/down.sh"
    exit 1
  fi
  rm -f "$f"
done
rm -f "$LOG_DIR"/gw-01.log "$LOG_DIR"/gw-01-history.db "$LOG_DIR"/mcu-c-01.log "$LOG_DIR"/mcu-c-01.jsonl \
      "$LOG_DIR"/mcu-cpp-01.log "$LOG_DIR"/mcu-cpp-01.jsonl "$LOG_DIR"/socat.log
rm -rf "${RUN_DIR:?}"/gw/* "$RUN_DIR"/uart-mcu "$RUN_DIR"/uart-gw

for bin in "$BIN_MCU_C_01" "$BIN_MCU_CPP_01" "$BIN_GW"; do
  test -x "$bin" || { log "ビルドされていない：$bin（scripts/build.sh）"; exit 1; }
done

start() { # start <名前> <ログ> <コマンド...>：セッションを分けて裏で動かし、pid を残す
  name=$1
  out=$2
  shift 2
  setsid "$@" >"$out" 2>&1 </dev/null &
  echo $! >"$PID_DIR/$name.pid"
  log "起動：$name（pid $!）"
}

alive() {
  kill -0 "$(cat "$PID_DIR/$1.pid")" 2>/dev/null
}

if [ "${IOTSI_SKIP_CLEAR_RETAINED:-}" != 1 ]; then # テストは観測を始める前に自分で消す
  log "retain の state を消す"
  (cd /work && uv run --frozen python -m tests.support.retained)
fi

start socat "$LOG_DIR/socat.log" socat -d -d \
  "pty,raw,echo=0,link=$RUN_DIR/uart-mcu" "pty,raw,echo=0,link=$RUN_DIR/uart-gw"
wait_until 5 "socat の仮想シリアル" test -e "$RUN_DIR/uart-mcu" -a -e "$RUN_DIR/uart-gw"

start gw-01 "$LOG_DIR/gw-01.log" "$BIN_GW" --config /work/config/gw-01/gateway.yaml --uart "$RUN_DIR/uart-gw"
wait_until 15 "gw-01 の MQTT 接続" grep -q "event=mqtt_connected" "$LOG_DIR/gw-01.log"
wait_until 10 "gw-01 が UART を開く" grep -q "event=uart_link_up" "$LOG_DIR/gw-01.log"

start mcu-c-01 "$LOG_DIR/mcu-c-01.log" "$BIN_MCU_C_01" --log "$LOG_DIR/mcu-c-01.jsonl" "$RUN_DIR/uart-mcu"
wait_until 10 "mcu-c-01 の起動（ログの boot）" grep -q '"boot"' "$LOG_DIR/mcu-c-01.jsonl"

start mcu-cpp-01 "$LOG_DIR/mcu-cpp-01.log" "$BIN_MCU_CPP_01" --broker mosquitto:1883 --log "$LOG_DIR/mcu-cpp-01.jsonl"

for name in socat gw-01 mcu-c-01 mcu-cpp-01; do
  alive "$name" || { log "$name が終了した（logs/ を見る）"; exit 1; }
done
log "起動完了"
