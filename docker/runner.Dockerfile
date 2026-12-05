# 結合テストの実行環境（ビルドと実行）。CI（ubuntu-latest）と同じ Ubuntu 24.04。
# 3作品のホスト版のビルドに要るもの（各作品の README・deps-apt.txt）＋ uv。UART は自前の中継（tests/support/uart_relay.py）。
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential cmake ninja-build git ca-certificates curl pkg-config tzdata \
      python3 \
      libmosquitto-dev libyaml-cpp-dev nlohmann-json3-dev libspdlog-dev \
      sqlite3 procps \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /uvx /usr/local/bin/

ENV IOTSI_IN_CONTAINER=1 \
    HOME=/tmp \
    UV_CACHE_DIR=/work/build/uv-cache \
    UV_PROJECT_ENVIRONMENT=/work/build/venv \
    UV_PYTHON_PREFERENCE=only-system \
    IOTSPEC_MQTT_URL=mqtt://mosquitto:1883
WORKDIR /work
