# versions.lock

どのタグの組み合わせで結合テストを流したかの記録。submodule は下のコミットに固定する（`git submodule status` がタグのまま）。

| submodule | 作品 | device_id | タグ | コミット |
|---|---|---|---|---|
| `external/iot-common-spec` | 共通仕様 | — | v0.2.9 | `25d51e9d6a9b8df9e5a42a49d35a9746bec7b558` |
| `external/iot-thermal-guard-stm32` | 作品01 | mcu-c-01 | v0.2.1 | `47eeb515f5731767857985931812083e262e2d7a` |
| `external/iot-modular-node-esp32` | 作品02 | mcu-cpp-01 | v0.1.4 | `2f9589ffa6e55ff4e4df8cce85d8a707bdfec140` |
| `external/iot-control-hub-rpi` | 作品03 | gw-01 | v0.9.9 | `3506ad6bfe7384a26f73a2e6f29e0045cb12c342` |
| `external/iot-env-manager-rpi` | 作品04 | app-01 | v0.9.1 | `89d74cb3a562776e795bb04cced7e39918c34c55` |

- 作品03 は v0.9.3 で gw-01 が自分の BOOT を出すようになった（findings F1 の修正、作品03 PR #11。v0.9.2 では S1 の gw-01 の BOOT が不合格だった）
- 作品01 v0.2.1・作品02 v0.1.3 は、自身の submodule でも共通仕様 v0.2.6 を取り込んでいる。作品03 v0.9.4 は v0.2.6 #56（UART デバイスを STATE で online に戻す）の修正版
- 作品02 v0.1.4・作品03 v0.9.5 は共通仕様 v0.2.7 への追随版。作品03 v0.9.5 は MQTT のデバイスへの cmd に expires_at（最初の送信＋10秒）を付け、TIMED_OUT を最初の送信＋12秒にした（v0.2.7 #60）。v0.9.6 は findings F2 の修正版（cmd の ts・expires_at・TIMED_OUT の期限を同じ system 時刻から作り、failed の直前に system 時刻でも確かめる）。作品02 は製品のコードを変えていない（過ぎた cmd を rejected（expired）で弾く動きはもとからある）。作品01 は v0.2.7 の影響がない（#63）ので v0.2.1 のまま
- 作品03 のビルドは `-DFETCHCONTENT_SOURCE_DIR_IOTSPEC=external/iot-common-spec` で、この表の共通仕様（P5 は v0.2.8、P6 から v0.2.9）を使う
- 作品04 v0.9.0 は自身の submodule で共通仕様 v0.2.8 を取り込む（P5 で追加）。結合リポジトリの共通仕様も P5 で v0.2.8 に上げた（v0.2.8 は #65：CLOCK_SKEW の発行は作品03 だけ）
- P6 で共通仕様 v0.2.9（#66 event の detail の必須の形、#67 request/ack の limited・applied、#68 `iotspec-sim run --start`、#69 DATA_DROPPED の数え方）・作品03 v0.9.9・作品04 v0.9.1 に上げた。作品04 v0.9.1 は自身の submodule でも v0.2.9 を取り込み、DB の移行 0005（要求の limited・applied）が増えた（`scripts/proc.sh` が作品04 の起動のたびに `app04 db upgrade` を流す）。作品01 v0.2.1・作品02 v0.1.4 はそのまま

## 実際の固定（作品の中の submodule を含む）

`scripts/submodules.sh lock` が `git submodule status --recursive` から書き出す。`scripts/test.sh` は最初に
`scripts/submodules.sh check` で、この表と上の表が実際の submodule と一致するかを確かめ、違えば止める。
作品ごとに中の共通仕様の版が違うのは正常（そろえることは強制しない）。submodule の更新は `scripts/submodules.sh update`
（`git submodule update --init --recursive`）で行う。

<!-- submodules:begin（scripts/submodules.sh lock が書く。手で直さない） -->
| パス | 入れ物 | タグ | コミット |
|---|---|---|---|
| `external/iot-common-spec` | （このリポジトリ） | v0.2.9 | `25d51e9d6a9b8df9e5a42a49d35a9746bec7b558` |
| `external/iot-control-hub-rpi` | （このリポジトリ） | v0.9.9 | `3506ad6bfe7384a26f73a2e6f29e0045cb12c342` |
| `external/iot-env-manager-rpi` | （このリポジトリ） | v0.9.1 | `89d74cb3a562776e795bb04cced7e39918c34c55` |
| `external/iot-env-manager-rpi/external/iot-common-spec` | iot-env-manager-rpi | v0.2.9 | `25d51e9d6a9b8df9e5a42a49d35a9746bec7b558` |
| `external/iot-modular-node-esp32` | （このリポジトリ） | v0.1.4 | `2f9589ffa6e55ff4e4df8cce85d8a707bdfec140` |
| `external/iot-modular-node-esp32/external/iot-common-spec` | iot-modular-node-esp32 | v0.2.7 | `eec70c2f6cc2b16f52ac7e84d2d127d7e7521186` |
| `external/iot-thermal-guard-stm32` | （このリポジトリ） | v0.2.1 | `47eeb515f5731767857985931812083e262e2d7a` |
| `external/iot-thermal-guard-stm32/external/iot-common-spec` | iot-thermal-guard-stm32 | v0.2.6 | `fdd582fa698141ea025d757f494340d6e201c2a4` |
| `external/iot-thermal-guard-stm32/third_party/cmsis_core` | iot-thermal-guard-stm32 | v5.9.0_20250520 | `b7487de1303e2eb77c402432e368691e9dcfb5f0` |
| `external/iot-thermal-guard-stm32/third_party/cmsis_device_f4` | iot-thermal-guard-stm32 | v2.6.12 | `8c79dcf2f1d866d139a5d66240083ae6194b6dd1` |
| `external/iot-thermal-guard-stm32/third_party/stm32f4xx_hal_driver` | iot-thermal-guard-stm32 | v1.8.6 | `6ef30cf0ef6cc29ad518f37b9e6de89b6b815f90` |
| `external/iot-thermal-guard-stm32/third_party/unity` | iot-thermal-guard-stm32 | v2.7.0 | `b6763fbd9cedfacaa89e2ad9fd00d615a234e355` |
<!-- submodules:end -->

## 合格した組み合わせ

フェーズのタグごとに、全シナリオが3回とも合格した版の組み合わせ。日ごとの記録は下の「結果」。

| タグ | 日付 | シナリオ | 共通仕様 | 作品01 | 作品02 | 作品03 | 作品04 | 結果 |
|---|---|---|---|---|---|---|---|---|
| v0.1.0 | 2026-12-05 | S1 | v0.2.5 | v0.2.0 | v0.1.2 | v0.9.3 | 代役 | 16/16 を3回 |
| v0.2.0 | 2026-12-06 | S1〜S4b | v0.2.6 | v0.2.1 | v0.1.3 | v0.9.4 | 代役 | 37/37 を3回 |
| v0.3.0 | 2026-12-11 | S1〜S8 | v0.2.7 | v0.2.1 | v0.1.4 | v0.9.6 | 代役 | 59/59 を3回 |
| v1.0.0 | 2026-12-17 | S1〜S10 | v0.2.8 | v0.2.1 | v0.1.4 | v0.9.6 | v0.9.0 | 77/77 を3回 |
| v1.1.0 | 2026-12-20 | S1〜S10 | v0.2.9 | v0.2.1 | v0.1.4 | v0.9.9 | v0.9.1 | 88/88 を3回 |

## 結果

| 日付 | フェーズ | シナリオ | 結果 |
|---|---|---|---|
| 2026-12-05 | P1 | S1 起動とつながり | 不合格 15件中14件：作品03 v0.9.2 で gw-01 の BOOT が来ない（findings F1） |
| 2026-12-05 | P1 | S1 起動とつながり | **合格 16/16**（作品03 v0.9.3。1回約2分。同じコンテナでの2回と、作り直したコンテナでの1回） |
| 2026-12-06 | P2 | S1・S2・S4・S4b と中継の単体テスト | **合格 33/33**（1回、3分24秒）。S2 7/7、S4 3/3、S4b 3/3（gw-01 の再起動の前に指令がない形） |
| 2026-12-06 | P2 | S3 UART の断と回復 | 長い断の回復だけ停止：作品03 v0.9.3 は次の定期 STATE まで offline のまま（OQ #5、v0.2.6 で仕様化 → 作品03 v0.9.4 の予定）。短い断と再同期は合格 |
| 2026-12-06 | P2 | S4b 再起動の前に指令がある形 | 停止：cmd_ref の重なりで GET_STATUS に STATE が返らない（OQ #6、v0.2.6 で仕様化 → 作品01・作品03 の修正版） |
| 2026-12-06 | P2 | S1・S2・S4 と中継の単体テスト（共通仕様 v0.2.6・01 v0.2.1・02 v0.1.3・03 v0.9.3） | **合格 30/30**（1回、3分19秒） |
| 2026-12-06 | P2 | S4b（指令のあとの再起動を含む、同じ組み合わせ） | **合格 4/4**（v0.2.6 #57） |
| 2026-12-06 | P2 | S3（同じ組み合わせ） | 短い断・再同期は合格。長い断は #54 の LOST の送り直しまで確認し、online に戻らず停止（v0.2.6 #56 は作品03 v0.9.4 で入る予定） |
| 2026-12-06 | P2 | S1〜S4b と中継の単体テスト（共通仕様 v0.2.6・01 v0.2.1・02 v0.1.3・03 v0.9.4） | **合格 37/37 を3回**（3分49秒・3分52秒・3分49秒。S1 約122秒、S2 約62秒、S3 約22秒、S4 約14秒、S4b 約8秒）。S3 の長い断は #54（LOST の送り直し）と #56（GET_STATUS → STATE で online → DEVICE_ONLINE、つないでから 0.1〜0.2秒）まで自動で確かめた |
| 2026-12-10 | P3 | S1〜S8 と中継の単体テスト（共通仕様 v0.2.6・01 v0.2.1・02 v0.1.3・03 v0.9.4） | **合格 58/58 を3回**（6分13秒・6分14秒・6分15秒。ビルドを含めた全体で 6分18秒〜6分23秒）。S5 のリースは ack から 9.9秒で戻る。S7 の LWT は止めてから 15.1〜15.7秒。S8 の led_grow は online から (a) 約1秒・(b) 約3秒で 700・auto に戻る |
| 2026-12-10 | P3 | 止めているもの | S6 の request のリースを app-01 が送り直して保つ形（OQ #7）、S7 の再送切れのあとの遅れた実行（OQ #8。3回とも led_grow 500・manual で実行された。合否にせず report に記録）。どちらも v0.2.7 で決める |
| 2026-12-10 | P3 | S1〜S8 と中継の単体テスト（共通仕様 v0.2.7・01 v0.2.1・02 v0.1.4・03 v0.9.5） | 1・2回目は **合格 59/59**（6分34秒・6分35秒）。3回目は 58/59：S7 の長い停止で failed の request/ack が作品03 の時刻で最初の送信から 11.995秒（12秒より 5 ms 早い）に出て不合格（findings F2）。S6 の #59（要求元の送り直し）と S7 の #60（溜まっていた cmd は rejected（expired）で実行されない）は3回とも合格。ただしこの3回は、作品02 の中の submodule（共通仕様）が v0.1.4 の固定（v0.2.7）でなく v0.2.6 のままだった（`git submodule update --recursive` の漏れ）。直したあと S7 の長い停止を6回流し、6回とも合格（12.004〜12.010秒）。3回通しはやり直す |
| 2026-12-11 | P3 | S1〜S8 と中継の単体テスト（共通仕様 v0.2.7・01 v0.2.1・02 v0.1.4（中の共通仕様 v0.2.7）・03 v0.9.6。test.sh の最初の submodule の照合も3回とも一致） | **合格 59/59 を3回**（pytest 6分35秒・6分38秒・6分32秒。3回目はビルドを含めた全体で 6分42秒。1・2回目は pytest の前のビルド・環境の準備で 15〜30分止まった（1回目は作品03 のビルドが始まるまで、2回目は作品02 のビルドの途中。原因は確かめていない。テストの時間には入っていない）。S1 約123秒、S2 約62秒、S3 約22秒、S4 約14秒、S4b 約8秒、S5 約12秒、S6 約51秒、S6b 約47秒、S7 約29秒、S8 約24秒）。S7 の failed は作品03 の時刻で最初の送信から 12.001〜12.077秒（F2 は解決）、溜まっていた cmd は3回とも rejected（expired）。S6 の要求元の送り直しで約18.7秒保ち、やめて約9.5〜9.7秒で戻る |
| 2026-12-17 | P5 | S1〜S8 と中継の単体テスト（共通仕様を v0.2.8 に上げただけ。作品04 はまだ足していない） | **合格 59/59**（1回、pytest 6分34秒）。v0.2.8 で既存のシナリオは変わらない |
| 2026-12-17 | P5 | S1〜S10 と中継の単体テスト（共通仕様 v0.2.8・01 v0.2.1・02 v0.1.4・03 v0.9.6・04 v0.9.0。test.sh の最初の submodule の照合も3回とも一致） | **合格 77/77 を3回**（pytest 12分17秒・12分51秒・12分52秒。ビルドを含めた全体で 12分28秒〜12分59秒。CI の workflow_dispatch でも 77/77、12分15秒）。S1 約125秒、S2 約62秒、S3 約41秒、S4 約15秒、S4b 約9秒、S5 約25秒、S6 約117秒、S6b 約47秒、S7 約61秒、S8 約23秒、S9 約16秒、S10 約191〜229秒（window の始まりの分を待つ時間で変わる）。作品04：S5 の単発は ack から 9.55〜9.67秒で戻る、S6 の保持は 20.0秒ごとの送り直しで最初の ack から約 62.5〜62.8秒保って解除、S7 の gw-01 停止中の再送は 5.01秒後に1回で cmd は1回、作品02 停止中の failed は作品03 の時刻で 12.002〜12.005秒、S10 の SIGKILL のあと 60.69〜60.76秒で戻り、window は k＝0・1 → 再起動 → 2・3 と release（4）。途中、1回目の3回通しは Mac のスリープで止まったので数えず、caffeinate を付けてやり直した |
| 2026-12-20 | P6 | S1〜S10 と単体テスト（共通仕様 v0.2.9・01 v0.2.1・02 v0.1.4・03 v0.9.9・04 v0.9.1。test.sh の最初の submodule の照合も3回とも一致） | **合格 88/88 を3回**（pytest 12分46秒・12分50秒・12分53秒。ビルドを含めた全体で 12分55秒〜13分01秒）。増えた11件は、S6 の作品04 の limited の表示が1件、観測者の Schema 検査の単体テストが10件。S6 の作品04 の要求は3回とも request/ack の done に limited true・applied 1000 が付き、作品04 の API も同じ値、画面は「安全制約により 100% で実行しました」。DEVICE_OFFLINE は1回に30件、DEVICE_ONLINE は11件を観測し、Schema 違反は0件。DATA_DROPPED・CLOCK_SKEW は3回とも出なかった（DATA_DROPPED の形は単体テストで検査だけを確かめた）。作品04 の /health の時間切れは起きなかった |
