# iot-system-integration Phase 5：作品04 を本物にして4作品を結合する（v1.0.0）

io0323/iot-system-integration の P5 です。作品04（io0323/iot-env-manager-rpi v0.9.0、device_id `app-01`）を submodule で取り込み、
app-01 の代役（`tests/support/app01.py`）の一部を本物の作品04 に置き換え、新しいシナリオ S9・S10 を足して、4作品の結合をそろえます。
マージ後に io が v1.0.0 のタグを付けます。

## 決まっていること（io の決定、2026-12-17）
- **共通仕様は v0.2.8 で行う**。v0.2.9 の候補（作品04 の open-questions の OQ-4・9・11・12・25）はこのフェーズでは扱わない（v1.0.0 のあと v1.1.0 で取り込む）
- **代役は全部は置き換えない**。流れを確かめる部分を本物の作品04 にし、規約の細部を突く部分（同じ request_id の送り直し、lease 9秒の更新、schedule の優先度、
  pump の limited）は代役のまま残す。作品04 にテスト用の設定は足さない（作品04 のコードは変えない）

## 着手の前に
1. main を最新にし、`phase-5/app04` を切る。pyproject の version を `1.0.0.dev1` にする
2. `CLAUDE.md`・`README.md`・`docs/test-spec.md`・`docs/open-questions.md`・`docs/findings.md`・`versions.lock.md`・`tests/support/` を読む
3. 作品04 の README、`docs/design/02-detailed-design.md` の第3章（起動と reset_reason）・第6章（要求と保持）・第7章（スケジュール）・第8章（API）・第10章（設定とコマンド）を読む

## 手順

### 1. submodule と版（独立したコミット）
- `external/iot-common-spec` を v0.2.8 に上げる。作品03 のビルドは今と同じく `FETCHCONTENT_SOURCE_DIR_IOTSPEC` でこれを使う
- `external/iot-env-manager-rpi` を v0.9.0 で足す（中に iot-common-spec v0.2.8 の submodule がある）。更新はいつも `scripts/submodules.sh update`（`--init --recursive`）
- `scripts/submodules.sh lock` で versions.lock.md を書き直し、上の表に作品04 の行を足す
- この時点で S1〜S8 がそのまま合格することを確かめる。作品03 のビルドや既存のシナリオが v0.2.8 で落ちたら、作品のコードを変えずに docs/findings.md に書いて止め、報告する

### 2. 作品04 のビルドと起動
- `scripts/build.sh` に作品04 を足す：`external/iot-env-manager-rpi` で `uv sync --frozen`。**仮想環境は別にする**（runner は `UV_PROJECT_ENVIRONMENT=/work/build/venv` を
  全体に設定しているので、作品04 は `UV_PROJECT_ENVIRONMENT=$BUILD_DIR/venv04` を明示する）。Python は runner の 3.12
- `scripts/proc.sh` に `app-01` を足す（start・stop TERM|KILL・alive・signal）。起動の前に `app04 db upgrade`、そのあと `app04 serve --host 127.0.0.1 --port 8000`
- 作品04 の設定（環境変数。作品04 の README と詳細設計 第10章）：`APP04_SITE=home`、`APP04_MQTT_URL=mqtt://mosquitto:1883`、`APP04_MQTT_PASSWORD`（ほかの作品と同じ渡し方）、
  `APP04_SESSION_SECRET`（32バイト以上、テストのたびに作る）、`APP04_DB_PATH`・`APP04_STATE_DIR`・`APP04_DATA_DIR`（`$RUN_DIR/app04/` の下）、`APP04_PROFILES_DIR`（作品04 の中の共通仕様の profiles）
- 状態ディレクトリと DB は、指定がなければシナリオごとに新しくする（S10 は同じものを使って再起動する）
- テストから作品04 を呼ぶための API トークンは `app04 token create --role operator --name iotsi` で作る（平文は一度だけ出る）。HTTP は httpx（依存に足す）
- `tests/support/app04.py`：起動・停止、トークン、`POST /api/v1/requests`・`GET /api/v1/requests/{id}`・`POST/DELETE /api/v1/holds`・`GET /api/v1/devices`・
  `/readings/latest`・`/actuators`・`/events`・`/health` の薄い呼び出しと、要求が終端になるまでの条件待ち
- **同じシナリオの中で、本物の作品04 と代役を同時に動かさない**（どちらも app-01 名義で state・event を出し、retain の state を上書きしあうため）。
  代役を使う部分は作品04 を止めてから行う

### 3. 既存のシナリオに足す（本物の作品04）
期待値は共通仕様の節・決定番号と、作品04 の詳細設計の節を根拠にし、作品04 の実装から逆算しない。

- **S1 起動**：4作品を起動し、app-01 が state(online) → BOOT を1回（v0.2.6 #58）。新しい状態ディレクトリなので reset_reason は power_on・platform_reason no_previous_record（作品04 詳細設計 第3章）。
  作品04 の `/api/v1/devices` に gw-01・mcu-c-01（bridged_by gw-01）・mcu-cpp-01 が online で出る
- **S3 UART の断**：断の間に作品04 の API から mcu-c-01 への要求を出す。断の1秒後の要求は request/ack が failed（target_offline）、断の6秒後の要求は rejected（target_offline）で、
  作品04 の `GET /requests/{id}` の状態・理由が線の上の request/ack と一致する。代役の同じ確認は残す
- **S5 request → cmd → ack**：作品04 の API から mcu-cpp-01 の fan_main 300（lease_s 9）を出す。request → cmd（manual、origin request）→ cmd/ack done → request/ack accepted → done。
  作品04 の要求は done で cmd_id が線の上と同じ、`/actuators` で fan_main が 300・manual。同じ request_id の送り直しと pump の limited は代役のまま
  （作品04 は limited を表示しない：作品04 の OQ-12、v0.2.9 の候補）
- **S6 保持**：作品04 の API で led_grow 400 の保持を始める（until は数分先）。作品04 は lease_s 60、20秒ごとに**新しい request_id** で送り直し（v0.2.7 #59、作品04 詳細設計 第6章）、
  作品03 はそれぞれを新しい cmd_id の cmd にする。最初のリースの期限（60秒）を越えても led_grow は 400・manual のまま。
  `DELETE /holds/{id}` で release が出て 0・none に戻る。ルールの hold・schedule の優先度・lease 9秒の送り直しは代役のまま
- **S7 再送**：作品03（gw-01）を数秒 SIGSTOP し（gw-01 の LWT が出る時間より短く）、その間に作品04 の API から要求を出す。作品04 は同じ request_id・同じ payload で5秒ごとに再送し
  （最大3回、共通仕様 第4章）、SIGCONT のあと作品03 は1回だけ cmd を作って done を返す。作品02 を 20秒 SIGSTOP する部分は、作品04 から出した要求でも
  request/ack failed（target_offline）が最初の送信から12秒より前に来ないことを確かめる。代役の確認は残す

### 4. 新しいシナリオ
- **S9 取り込み**（`tests/test_s9_app04_ingest.py`）：4作品を動かしたまま、作品04 の API で次を確かめる
  - `/readings/latest` に mcu-c-01（作品01 の温度）と mcu-cpp-01（作品02 のチャネル）の値があり、線の上の telemetry と値・時刻が合う
  - `/events` に各作品の BOOT がある。`/health` の件数で重複・Schema 違反・時刻ずれが0
  - gw-01 を SIGKILL すると、作品04 で gw-01 は offline、mcu-c-01 は「不明」（bridged_by、共通仕様 第5章 v0.2.1）。起動し直すと online に戻る
  - 作品04 は CLOCK_SKEW を出さない（v0.2.8 #65）
- **S10 作品04 の再起動**（`tests/test_s10_app04_restart.py`）
  - 保持中に作品04 を SIGKILL：送り直しが止まり、作品03 は更新しない（#59）ので、最後の request の cmd/ack から lease_s（60秒）で led_grow が 0・none に戻る。
    起動し直すと state(online) → BOOT（watchdog・same_os_boot）、その保持は ended（restarted）で、再開しない
  - SIGTERM で止めて起動し直すと BOOT は software・clean_shutdown_marker（作品04 詳細設計 第3章）
  - スケジュールの重複：区間（window）のスケジュールを作り（次の分から数分）、区間の途中で作品04 を SIGKILL して起動し直す。
    再開した送り直しの request_id は `schedule_request_id(schedule_id, planned_at)` と一致し、同じ request_id の cmd は作品03 で1回だけ（第4章の重複排除）
- 待ちはすべて条件待ち（上限付き）。固定の sleep を使わない

### 5. 書類
- `docs/test-spec.md`：S1・S3・S5・S6・S7 の本物の作品04 の行、S9・S10 の行（根拠の節、結果）。代役のまま残した確認と、その理由（作品04 には操作の手段がない）も書く
- README：4作品の構成（作品04 を足す）、動かし方、結果の表、組み合わせ（versions.lock.md）。作品04 の詳細設計へのリンク
- CLAUDE.md：「04 の代わりは代役」の記述を今の分担に直し、P5 を書き足す。v1.0.0 の記述を更新
- 作品04・03 の不具合や仕様とのずれを見つけたら docs/findings.md に書いて止める（xfail にしない、作品のコードを変えない）

## 完了条件
- `scripts/test.sh` で S1〜S10 がすべて合格（3回続けて）。全体の時間を測って README に書く（目安を15分に改める。超えるならその理由を書く）
- lint（ruff check・format --check）が合格。CI（GitHub Actions）の全ジョブが緑
- versions.lock.md に、作品01 v0.2.1・作品02 v0.1.4・作品03 v0.9.6・作品04 v0.9.0・共通仕様 v0.2.8 の組み合わせで合格したことが記録されている

## 仕上げ
- 最後のコミットで pyproject の version を `1.0.0` にする（マージ後に io が v1.0.0 のタグを付ける）
- 整形だけの変更は独立したコミット。コミットの trailer の前には空行
- `gh pr create`。本文に：やったこと、完了条件の結果（3回の結果と時間）、代役に残した確認とその理由、見つけた findings・open-questions、v1.1.0（v0.2.9）への申し送り
- 作業で起動した Docker のコンテナは、このリポジトリのものだけを PR のあとに止める（ほかのプロジェクトのものには触らない）
- 仕様外の判断は docs/open-questions.md に書いて止める
