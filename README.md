# iot-system-integration

作品01〜03（将来は04も）のホスト版を1つの環境で起動し、結合して確かめるリポジトリ。進め方と決まりは [CLAUDE.md](CLAUDE.md)、固定した版は [versions.lock.md](versions.lock.md)。

```sh
git submodule update --init --recursive
scripts/test.sh                 # docker compose の環境 → 3作品のビルド → pytest
scripts/up.sh / scripts/down.sh # 3作品を起動・停止（ログは logs/）
```

## Mosquitto の設定

Mosquitto の conf（[deploy/mosquitto/mosquitto.conf](deploy/mosquitto/mosquitto.conf)）だけは自前にしている。拒否（`Denied PUBLISH` など）は debug レベルでしか出ないため、テストがそれを読めるようにログの段階を上げて（`log_type all`）ファイルにも書くためで、ACL とパスワードは iot-common-spec のもの（`deploy/mosquitto/acl` と `gen_passwd.sh`）をそのまま使っている。

## gw-01 の BOOT の reset_reason（作品03 v0.9.3）

作品03 は、履歴DB と同じディレクトリ（ここでは `/tmp/iotsi/gw`）に置く「正常停止の印」と「前回の OS の boot_id」で reset_reason を決める。
`scripts/up.sh` は起動のたびにこのディレクトリを空にするので、S1 の gw-01 は毎回「初回」（`power_on`・`no_previous_record`）になり、コンテナを作り直しても作り直さなくても変わらない。
空にしないで起動し直すと、前回 SIGTERM で止めたなら `software`（`clean_shutdown_marker`）、SIGKILL なら `watchdog`（`same_os_boot`）になる。
コンテナの OS の boot_id は Docker のホスト（Docker Desktop なら VM）のカーネルのもので、コンテナを作り直しても同じなので、`power_on`（`new_os_boot`）にはならない。
