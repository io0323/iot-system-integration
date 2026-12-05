# versions.lock

どのタグの組み合わせで結合テストを流したかの記録。submodule は下のコミットに固定する（`git submodule status` がタグのまま）。

| submodule | 作品 | device_id | タグ | コミット |
|---|---|---|---|---|
| `external/iot-common-spec` | 共通仕様 | — | v0.2.5 | `dca03c1f1850724462484a4dc910093e6730a4d7` |
| `external/iot-thermal-guard-stm32` | 作品01 | mcu-c-01 | v0.2.0 | `bab19091553e647cac26e8f863d64715d6d2c5de` |
| `external/iot-modular-node-esp32` | 作品02 | mcu-cpp-01 | v0.1.2 | `9c0e97cf61f28db022474605ed3e542dd00d824e` |
| `external/iot-control-hub-rpi` | 作品03 | gw-01 | v0.9.3 | `dfe1e66d3445468f45ce3a9ed6b697f9943f5227` |

- 作品03 は v0.9.3（gw-01 が自分の BOOT を出す版。findings F1 の修正、作品03 PR #11）。v0.9.2 では S1 の gw-01 の BOOT が不合格だった
- 作品01 v0.2.0 が取り込む共通仕様は v0.2.4（自身の submodule）。v0.2.5 は UART とゴールデンを変えていない（CHANGELOG v0.2.5「各作品への影響：作品01 なし」）
- 作品03 のビルドは `-DFETCHCONTENT_SOURCE_DIR_IOTSPEC=external/iot-common-spec` で、この表の v0.2.5 を使う

## 結果

| 日付 | フェーズ | シナリオ | 結果 |
|---|---|---|---|
| 2026-12-05 | P1 | S1 起動とつながり | 不合格 15件中14件：作品03 v0.9.2 で gw-01 の BOOT が来ない（findings F1） |
| 2026-12-05 | P1 | S1 起動とつながり | **合格 16/16**（作品03 v0.9.3。1回約2分。同じコンテナでの2回と、作り直したコンテナでの1回） |
