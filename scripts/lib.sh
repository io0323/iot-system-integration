# scripts/*.sh の共通部品（source して使う）。
# ホストから呼ばれたら runner コンテナの中で同じスクリプトを動かし直す（in_runner "$0" "$@"）。
set -eu

IOTSI_ROOT=$(cd "$(dirname "$0")/.." && pwd)
export IOTSI_UID="${IOTSI_UID:-$(id -u)}"
export IOTSI_GID="${IOTSI_GID:-$(id -g)}"
export IOTSPEC_MQTT_PASSWORD="${IOTSPEC_MQTT_PASSWORD:-iotspec-dev}"

# コンテナの中のパス（runner は /work にリポジトリを載せる）
RUN_DIR=/tmp/iotsi
LOG_DIR=/work/logs
BUILD_DIR=/work/build
BIN_MCU_C_01=$BUILD_DIR/work01/mcu_c_01
BIN_MCU_CPP_01=$BUILD_DIR/work02/mcu_cpp_01
BIN_GW=$BUILD_DIR/work03/bin/iot-gw
BIN_GWCTL=$BUILD_DIR/work03/bin/gwctl
PY=$BUILD_DIR/venv/bin/python
# 作品04 は自分の仮想環境（uv sync を作品04 のディレクトリで、UV_PROJECT_ENVIRONMENT を別にして作る）
VENV_APP04=$BUILD_DIR/venv04
BIN_APP04=$VENV_APP04/bin/app04
APP04_DIR=$RUN_DIR/app04
APP04_URL=http://127.0.0.1:8000
PID_DIR=$RUN_DIR/pids
UART_MCU=$RUN_DIR/uart-mcu
UART_GW=$RUN_DIR/uart-gw
RELAY_CTL=$RUN_DIR/uart-relay.sock

compose() {
  docker compose -f "$IOTSI_ROOT/docker-compose.yml" "$@"
}

# Mosquitto と runner を立てる（ホスト側）。パスワードは iot-common-spec の gen_passwd.sh で作る。
env_up() {
  mkdir -p "$IOTSI_ROOT/logs/mosquitto"
  if [ ! -s "$IOTSI_ROOT/external/iot-common-spec/deploy/mosquitto/passwd" ]; then
    "$IOTSI_ROOT/external/iot-common-spec/deploy/mosquitto/gen_passwd.sh" >/dev/null
  fi
  compose up -d --build --wait >/dev/null 2>&1 || compose up -d --build
}

in_runner() {
  if [ "${IOTSI_IN_CONTAINER:-}" = 1 ]; then
    return 0
  fi
  script=$1
  shift
  env_up
  rel=${script#"$IOTSI_ROOT"/}
  case $rel in /*) rel=scripts/$(basename "$script") ;; esac
  exec docker compose -f "$IOTSI_ROOT/docker-compose.yml" exec -T runner "/work/$rel" "$@"
}

log() {
  printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*" >&2
}

# 条件待ち（上限つき）：wait_until <秒> <説明> <コマンド...>
wait_until() {
  limit=$1
  what=$2
  shift 2
  end=$(( $(date +%s) + limit ))
  while ! "$@" >/dev/null 2>&1; do
    if [ "$(date +%s)" -ge "$end" ]; then
      log "待ちきれない（${limit}秒）：$what"
      return 1
    fi
    sleep 0.1
  done
}
