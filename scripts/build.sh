#!/bin/sh
# 4作品をビルドする（runner コンテナの中。ホストから呼んでもコンテナで動く）。
# 各作品の README の手順（プリセット）どおりに configure し、出力先だけ build/ に変える（作品のファイルは変えない）。
#   作品01：cmake --preset host-debug（ASan・UBSan）→ mcu_c_01
#   作品02：cmake --preset host-debug（ASan・UBSan）→ mcu_cpp_01
#   作品03：cmake --preset debug、iot-common-spec は submodule（FETCHCONTENT_SOURCE_DIR_IOTSPEC）→ iot-gw・gwctl
#   作品04：作品04 のディレクトリで uv sync --frozen → app04。仮想環境は結合テストのもの（UV_PROJECT_ENVIRONMENT=build/venv）と
#           分けて build/venv04 に作る（Python は runner の 3.12）
# Python の環境（uv sync）もここで作る。
. "$(dirname "$0")/lib.sh"
in_runner "$0" "$@"

JOBS=${JOBS:-$(nproc)}
EXT=/work/external

log "作品01（mcu-c-01）"
(cd $EXT/iot-thermal-guard-stm32 && cmake --preset host-debug -B $BUILD_DIR/work01 >/dev/null)
cmake --build $BUILD_DIR/work01 --target mcu_c_01 -j "$JOBS"

log "作品02（mcu-cpp-01）"
(cd $EXT/iot-modular-node-esp32 && cmake --preset host-debug -B $BUILD_DIR/work02 >/dev/null)
cmake --build $BUILD_DIR/work02 --target mcu_cpp_01 -j "$JOBS"

log "作品03（gw-01）"
# 共通仕様は FETCHCONTENT_SOURCE_DIR で external/iot-common-spec（versions.lock.md の版）を使う。
# 作品03 の IOTSPEC_REF（取りに行くタグ）はこのとき使われないので渡さない
(cd $EXT/iot-control-hub-rpi && cmake --preset debug -B $BUILD_DIR/work03 \
   -DFETCHCONTENT_SOURCE_DIR_IOTSPEC=$EXT/iot-common-spec >/dev/null)
cmake --build $BUILD_DIR/work03 --target iot-gw gwctl -j "$JOBS"

log "作品04（app-01）"
(cd $EXT/iot-env-manager-rpi && UV_PROJECT_ENVIRONMENT=$VENV_APP04 uv sync --frozen)

log "Python（uv sync）"
cd /work && uv sync --frozen

for bin in "$BIN_MCU_C_01" "$BIN_MCU_CPP_01" "$BIN_GW" "$BIN_GWCTL" "$BIN_APP04"; do
  test -x "$bin" || { log "できていない：$bin"; exit 1; }
done
log "ビルド完了"
