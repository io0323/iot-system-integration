# versions.lock

どのタグの組み合わせで結合テストを流したかの記録。submodule は下のコミットに固定する（`git submodule status` がタグのまま）。

| submodule | 作品 | device_id | タグ | コミット |
|---|---|---|---|---|
| `external/iot-common-spec` | 共通仕様 | — | v0.2.5 | `dca03c1f1850724462484a4dc910093e6730a4d7` |
| `external/iot-thermal-guard-stm32` | 作品01 | mcu-c-01 | v0.2.0 | `bab19091553e647cac26e8f863d64715d6d2c5de` |
| `external/iot-modular-node-esp32` | 作品02 | mcu-cpp-01 | v0.1.2 | `9c0e97cf61f28db022474605ed3e542dd00d824e` |
| `external/iot-control-hub-rpi` | 作品03 | gw-01 | v0.9.2 | `fd41e2762312259e4754971b9a8f69696dac0b4f` |

- 作品03 は CLAUDE.md の「v0.9.0 以降」のうち最新の v0.9.2（共通仕様 v0.2.5 に追随した版）
- 作品01 v0.2.0 が取り込む共通仕様は v0.2.4（自身の submodule）。v0.2.5 は UART とゴールデンを変えていない（CHANGELOG v0.2.5「各作品への影響：作品01 なし」）
- 作品03 のビルドは `-DFETCHCONTENT_SOURCE_DIR_IOTSPEC=external/iot-common-spec` で、この表の v0.2.5 を使う

## 結果

| 日付 | フェーズ | シナリオ | 結果 |
|---|---|---|---|
