# iot-system-integration

[![integration](https://github.com/io0323/iot-system-integration/actions/workflows/integration.yml/badge.svg)](https://github.com/io0323/iot-system-integration/actions/workflows/integration.yml)

作品01〜03（将来は04も）のホスト版を1つの環境で起動し、結合して確かめるリポジトリ。進め方と決まりは [CLAUDE.md](CLAUDE.md)、固定した版は [versions.lock.md](versions.lock.md)。
期待値は共通仕様 [iot-common-spec](https://github.com/io0323/iot-common-spec) の節と決定番号を根拠にしている（シナリオと根拠の対応は [docs/test-spec.md](docs/test-spec.md)）。

| 作品 | リポジトリ | device_id | つながり |
|---|---|---|---|
| 01 | [iot-thermal-guard-stm32](https://github.com/io0323/iot-thermal-guard-stm32) | mcu-c-01 | UART で 03 へ |
| 02 | [iot-modular-node-esp32](https://github.com/io0323/iot-modular-node-esp32) | mcu-cpp-01 | MQTT |
| 03 | [iot-control-hub-rpi](https://github.com/io0323/iot-control-hub-rpi) | gw-01 | MQTT、01 の変換 |
| 04 の代わり | iotspec のシミュレータ（role app-01） | app-01 | MQTT で request を出す |

## 最新の結果

v0.3.0（2026-12-11）：共通仕様 v0.2.7・作品01 v0.2.1・作品02 v0.1.4・作品03 v0.9.6 で、S1〜S8 が 59/59 を3回とも合格（pytest 1回約6分35秒）。
これまでの組み合わせと日ごとの記録は [versions.lock.md](versions.lock.md) の「合格した組み合わせ」と「結果」。

| シナリオ | 内容 |
|---|---|
| S1 | 起動とつながり（3台の online・BOOT・telemetry） |
| S2 | 01⇔03 の UART の変換 |
| S3 | UART の断と回復 |
| S4・S4b | 作品01 の再起動、gw-01 の再起動 |
| S5 | request → cmd → ack |
| S6・S6b | リースの更新と期限切れ・調停、ポンプの安全制約 |
| S7 | 再送と重複排除、期限を過ぎた cmd は実行されない |
| S8 | 作品02 の再起動 |

## 動かし方

Docker（Compose）と git があればよい。ビルドと pytest は runner コンテナ（Ubuntu 24.04）の中で動く。

```sh
scripts/submodules.sh update    # git submodule update --init --recursive と、versions.lock.md の「実際の固定」の書き出し
scripts/test.sh                 # versions.lock.md と submodule の確認 → docker compose の環境 → 3作品のビルド → pytest
scripts/up.sh / scripts/down.sh # 3作品を起動・停止（ログは logs/）
```

submodule の更新は必ず `scripts/submodules.sh update`（`--init --recursive`）で行う。作品の中の submodule（作品ごとの共通仕様の版）が
古いままになるのを防ぐため（P3 で、作品02 の中の共通仕様が v0.2.6 のまま3回流してしまった）。`scripts/test.sh` は最初に
`scripts/submodules.sh check` で versions.lock.md と実際の submodule（中のものも含む）を比べ、違えば止める。

## Mosquitto の設定

Mosquitto の conf（[deploy/mosquitto/mosquitto.conf](deploy/mosquitto/mosquitto.conf)）だけは自前にしている。拒否（`Denied PUBLISH` など）は debug レベルでしか出ないため、テストがそれを読めるようにログの段階を上げて（`log_type all`）ファイルにも書くためで、ACL とパスワードは iot-common-spec のもの（`deploy/mosquitto/acl` と `gen_passwd.sh`）をそのまま使っている。

## gw-01 の BOOT の reset_reason（作品03 v0.9.3）

作品03 は、履歴DB と同じディレクトリ（ここでは `/tmp/iotsi/gw`）に置く「正常停止の印」と「前回の OS の boot_id」で reset_reason を決める。
`scripts/up.sh` は起動のたびにこのディレクトリを空にするので、S1 の gw-01 は毎回「初回」（`power_on`・`no_previous_record`）になり、コンテナを作り直しても作り直さなくても変わらない。
空にしないで起動し直すと、前回 SIGTERM で止めたなら `software`（`clean_shutdown_marker`）、SIGKILL なら `watchdog`（`same_os_boot`）になる。
コンテナの OS の boot_id は Docker のホスト（Docker Desktop なら VM）のカーネルのもので、コンテナを作り直しても同じなので、`power_on`（`new_os_boot`）にはならない。

## UART の断を自前の中継で作る理由

作品01 と作品03 は、それぞれ固定のパスの pty（`/tmp/iotsi/uart-mcu`・`/tmp/iotsi/uart-gw`）を開き、その間を [tests/support/uart_relay.py](tests/support/uart_relay.py) がつなぐ。
socat でつなぐと、断を作るには socat を止めるしかない。止めると pty が閉じ、作品01 は読み出しが 0 または EIO になって終了する（作品01 のホスト版の仕様で、不具合ではない）。
それでは「回線が切れた」ではなく「作品01 が止まった」になり、断の最中の作品01 の動き（10秒で UPSTREAM_LOST、手動指定の解除）を確かめられない。
自前の中継は pty を開いたまま、切っている間のバイトを両方向とも捨てる（途中のフレームも切れる）。片側が閉じて開き直しても相手に EOF を見せないので、作品01 や gw-01 を起動し直すシナリオにも使える。
切り替えの時刻と、方向ごとの中継・破棄のバイト数とフレームは `logs/uart-relay.jsonl` に残る。

## テストのコードの検査

```sh
scripts/lint.sh   # tests/ に ruff check と ruff format --check（pyproject.toml の dev の依存）
```

## CI

[.github/workflows/integration.yml](.github/workflows/integration.yml)：PR と main への push のたびに、ubuntu-latest で
`scripts/submodules.sh check` → `scripts/lint.sh` → `scripts/test.sh`（S1〜S8 を全部）を流す。ログ（`logs/`）は成果物として14日残す。
