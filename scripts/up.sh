#!/bin/sh
# 作品を起動する（runner コンテナの中。ホストから呼んでもコンテナで動く）。
#   1. 前回の retain の state を消す（受信側が「前回の online」を今回のものと取り違えないように）
#   2. gw-01 の状態ディレクトリ（履歴DB・正常停止の印・前回の OS の boot_id）と、作品04 のディレクトリ
#      （DB・状態ディレクトリ・セッションの鍵・API トークン）を空にする（P2 決定事項3。作品04 は P5）
#   *. IOTSI_START_APP04=1 なら app-01（作品04）を最初に起動する（ほかの作品の BOOT を受けられるように）。
#      作品04 の代役（tests/support/app01.py）と同時に動かさないため、既定では起動しない
#   3. UART の中継（tests/support/uart_relay.py）：/tmp/iotsi/uart-mcu（作品01）⇔ /tmp/iotsi/uart-gw（作品03）
#   4. gw-01（作品03）→ MQTT 接続と UART を開くのを待つ
#   5. mcu-c-01（作品01）：起動直後の STATE → BOOT を gw-01 が受けられるよう、gw-01 が UART を開いた後に起動
#   6. mcu-cpp-01（作品02）
# 起動の指定は scripts/proc.sh の環境変数（作品01 のシナリオ CSV など）。止めるのは scripts/down.sh。
. "$(dirname "$0")/lib.sh"
in_runner "$0" "$@"

mkdir -p "$PID_DIR" "$RUN_DIR/gw" "$LOG_DIR"
for f in "$PID_DIR"/*.pid; do
  [ -e "$f" ] || continue
  if kill -0 "$(cat "$f")" 2>/dev/null; then
    log "すでに動いている（$(basename "$f" .pid)）。先に scripts/down.sh"
    exit 1
  fi
  rm -f "$f"
done
for bin in "$BIN_MCU_C_01" "$BIN_MCU_CPP_01" "$BIN_GW"; do
  test -x "$bin" || { log "ビルドされていない：$bin（scripts/build.sh）"; exit 1; }
done
rm -f "$LOG_DIR"/gw-01.log "$LOG_DIR"/gw-01-history.db "$LOG_DIR"/mcu-c-01*.log "$LOG_DIR"/mcu-c-01*.jsonl \
      "$LOG_DIR"/mcu-cpp-01*.log "$LOG_DIR"/mcu-cpp-01*.jsonl "$LOG_DIR"/uart-relay.log "$LOG_DIR"/uart-relay.jsonl
rm -f "$LOG_DIR"/app-01.log
rm -rf "${RUN_DIR:?}"/gw/* "${RUN_DIR:?}"/app04

if [ "${IOTSI_SKIP_CLEAR_RETAINED:-}" != 1 ]; then # テストは観測を始める前に自分で消す
  log "retain の state を消す"
  (cd /work && "$PY" -m tests.support.retained)
fi

P=/work/scripts/proc.sh
if [ "${IOTSI_START_APP04:-}" = 1 ]; then
  test -x "$BIN_APP04" || { log "ビルドされていない：$BIN_APP04（scripts/build.sh）"; exit 1; }
  $P start app-01
fi
$P start relay
$P start gw-01
$P start mcu-c-01
$P start mcu-cpp-01
log "起動完了"
