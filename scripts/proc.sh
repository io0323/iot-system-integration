#!/bin/sh
# 1つのプロセスを起動・停止する（runner コンテナの中）。up.sh・down.sh とテスト（再起動のシナリオ）が使う。
#   scripts/proc.sh start <relay|gw-01|mcu-c-01|mcu-cpp-01|app-01>
#   scripts/proc.sh stop  <名前> [TERM|KILL]       既定は TERM。10秒で止まらなければ KILL
#   scripts/proc.sh alive <名前>                   動いていれば終了コード 0
#   scripts/proc.sh signal <名前> <STOP|CONT>      シグナルを送るだけ（応答なしを作る。終わるのを待たない）
# 起動の指定（環境変数）：
#   IOTSI_MCU_C_01_SCENARIO  作品01 の --scenario（CSV のパス）。なければ既定（--temp 25.0 相当）
#   IOTSI_MCU_C_01_LOG       作品01 の --log（既定 logs/mcu-c-01.jsonl）。起動し直すたびに別の名前にする
#   MCU_C_01_RESET_REASON    作品01 のリセット要因（作品01 の README。なければ power_on）
#   IOTSI_MCU_CPP_01_ARGS    作品02 の起動時の引数（--sim・--sim-fault など、作品02 の README「デバッグ入力」）。空白で区切る
#   IOTSI_MCU_CPP_01_LOG     作品02 の --log（既定 logs/mcu-cpp-01.jsonl）。起動し直すたびに別の名前にする
#   MCU_CPP_01_RESET_REASON  作品02 のリセット要因（作品02 の README。なければ power_on）
# app-01（作品04）：$APP04_DIR（/tmp/iotsi/app04）に DB・状態ディレクトリ・レポートを置く。起動の前に app04 db upgrade。
#   セッションの鍵・API トークン（operator）・画面のユーザー（iotsi、operator）は、そのディレクトリに無ければ作る（up.sh が
#   シナリオごとにディレクトリを空にする。起動し直すときは前のものを使う）。テストは $APP04_DIR の token・password から読む
# ログは logs/ に追記する（起動し直しても前のログを残す）。
. "$(dirname "$0")/lib.sh"
in_runner "$0" "$@"

action=${1:?start|stop|alive}
name=${2:?名前}
mkdir -p "$PID_DIR" "$RUN_DIR/gw" "$LOG_DIR"
pid_file=$PID_DIR/$name.pid

is_alive() {
  [ -e "$pid_file" ] && kill -0 "$(cat "$pid_file")" 2>/dev/null
}

app04_env() { # 作品04 の設定（作品04 の README「設定」、詳細設計 第10章）
  export APP04_SITE=home \
    APP04_MQTT_URL=mqtt://mosquitto:1883 \
    APP04_MQTT_PASSWORD="$IOTSPEC_MQTT_PASSWORD" \
    APP04_DB_PATH="$APP04_DIR/app04.db" \
    APP04_STATE_DIR="$APP04_DIR/state" \
    APP04_DATA_DIR="$APP04_DIR/data" \
    APP04_PROFILES_DIR=/work/external/iot-env-manager-rpi/external/iot-common-spec/profiles
}

count() { # count <パターン> <ファイル>：一致する行の数（ファイルがなければ 0）
  n=$(grep -c "$1" "$2" 2>/dev/null) || true
  echo "${n:-0}"
}

spawn() { # spawn <ログ> <コマンド...>：セッションを分けて裏で動かし、pid を残す
  out=$1
  shift
  setsid "$@" >>"$out" 2>&1 </dev/null &
  echo $! >"$pid_file"
  log "起動：$name（pid $!）"
}

case $action in
alive)
  is_alive
  ;;
signal)
  sig=${3:?STOP|CONT}
  is_alive || { log "動いていない：$name"; exit 1; }
  kill "-$sig" "$(cat "$pid_file")"
  log "シグナル（$sig）：$name"
  ;;
start)
  if is_alive; then
    log "すでに動いている：$name"
    exit 1
  fi
  case $name in
  relay)
    rm -f "$RELAY_CTL"
    spawn "$LOG_DIR/uart-relay.log" "$PY" -m tests.support.uart_relay \
      --mcu "$UART_MCU" --gw "$UART_GW" --control "$RELAY_CTL" --log "$LOG_DIR/uart-relay.jsonl"
    wait_until 10 "中継の起動" test -S "$RELAY_CTL"
    ;;
  gw-01)
    gw_log=$LOG_DIR/gw-01.log
    connected=$(count "event=mqtt_connected" "$gw_log")
    linked=$(count "event=uart_link_up" "$gw_log")
    spawn "$gw_log" "$BIN_GW" --config /work/config/gw-01/gateway.yaml --uart "$UART_GW"
    wait_until 15 "gw-01 の MQTT 接続" sh -c "[ \$(grep -c event=mqtt_connected $gw_log 2>/dev/null || true) -gt $connected ]"
    wait_until 10 "gw-01 が UART を開く" sh -c "[ \$(grep -c event=uart_link_up $gw_log 2>/dev/null || true) -gt $linked ]"
    ;;
  mcu-c-01)
    jsonl=${IOTSI_MCU_C_01_LOG:-$LOG_DIR/mcu-c-01.jsonl}
    set -- --log "$jsonl"
    if [ -n "${IOTSI_MCU_C_01_SCENARIO:-}" ]; then
      set -- "$@" --scenario "$IOTSI_MCU_C_01_SCENARIO"
    fi
    rm -f "$jsonl"
    spawn "$LOG_DIR/mcu-c-01.log" "$BIN_MCU_C_01" "$@" "$UART_MCU"
    wait_until 10 "mcu-c-01 の起動（ログの boot）" grep -q '"boot"' "$jsonl"
    ;;
  mcu-cpp-01)
    jsonl=${IOTSI_MCU_CPP_01_LOG:-$LOG_DIR/mcu-cpp-01.jsonl}
    rm -f "$jsonl"
    # 引数は空白で区切って渡す（値に空白を含む引数は使わない）
    # shellcheck disable=SC2086
    spawn "$LOG_DIR/mcu-cpp-01.log" "$BIN_MCU_CPP_01" --broker mosquitto:1883 --log "$jsonl" ${IOTSI_MCU_CPP_01_ARGS:-}
    wait_until 10 "mcu-cpp-01 の MQTT 接続（ログの connect ok）" grep -q '"ev":"connect","result":"ok"' "$jsonl"
    ;;
  app-01)
    app04_env
    mkdir -p "$APP04_DIR/state" "$APP04_DIR/data"
    if [ ! -s "$APP04_DIR/session-secret" ]; then
      (umask 077 && head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' >"$APP04_DIR/session-secret")
    fi
    APP04_SESSION_SECRET=$(cat "$APP04_DIR/session-secret")
    export APP04_SESSION_SECRET
    "$BIN_APP04" db upgrade >>"$LOG_DIR/app-01.log" 2>&1
    if [ ! -s "$APP04_DIR/token" ]; then
      (umask 077 && "$BIN_APP04" token create --role operator --name iotsi >"$APP04_DIR/token.new" &&
        mv "$APP04_DIR/token.new" "$APP04_DIR/token")
    fi
    if [ ! -s "$APP04_DIR/password" ]; then
      (umask 077 && head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n' >"$APP04_DIR/password.new" &&
        "$BIN_APP04" user create --role operator --name iotsi <"$APP04_DIR/password.new" >>"$LOG_DIR/app-01.log" 2>&1 &&
        mv "$APP04_DIR/password.new" "$APP04_DIR/password")
    fi
    spawn "$LOG_DIR/app-01.log" "$BIN_APP04" serve --host 127.0.0.1 --port 8000
    wait_until 30 "app-01 の MQTT 接続（/health）" sh -c "curl -sf $APP04_URL/health | grep -q '\"connected\":true'"
    ;;
  *)
    log "知らない名前：$name"
    exit 2
    ;;
  esac
  is_alive || { log "$name が終了した（logs/ を見る）"; exit 1; }
  ;;
stop)
  sig=${3:-TERM}
  [ -e "$pid_file" ] || exit 0
  pid=$(cat "$pid_file")
  if kill "-$sig" "$pid" 2>/dev/null; then
    i=0
    while kill -0 "$pid" 2>/dev/null && [ $i -lt 100 ]; do
      sleep 0.1
      i=$((i + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
      log "$name が止まらないので SIGKILL"
      kill -KILL "$pid" 2>/dev/null || true
    fi
  fi
  rm -f "$pid_file"
  log "停止（$sig）：$name"
  ;;
*)
  log "知らない操作：$action"
  exit 2
  ;;
esac
