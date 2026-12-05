# iot-system-integration

作品01〜03（将来は04も）のホスト版を1つの環境で起動し、結合して確かめるリポジトリ。進め方と決まりは [CLAUDE.md](CLAUDE.md)、固定した版は [versions.lock.md](versions.lock.md)。

```sh
git submodule update --init --recursive
scripts/test.sh                 # docker compose の環境 → 3作品のビルド → pytest
scripts/up.sh / scripts/down.sh # 3作品を起動・停止（ログは logs/）
```

## Mosquitto の設定

Mosquitto の conf（[deploy/mosquitto/mosquitto.conf](deploy/mosquitto/mosquitto.conf)）だけは自前にしている。拒否（`Denied PUBLISH` など）は debug レベルでしか出ないため、テストがそれを読めるようにログの段階を上げて（`log_type all`）ファイルにも書くためで、ACL とパスワードは iot-common-spec のもの（`deploy/mosquitto/acl` と `gen_passwd.sh`）をそのまま使っている。
