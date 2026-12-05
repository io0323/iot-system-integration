# iot-system-integration

作品01〜03（将来は04も）をホスト版で結合して通しで確かめるリポジトリ。

## 前提
- 共通仕様は iot-common-spec（docs/spec.md・schemas/・CHANGELOG・open-questions）が正。
  テストの期待値は必ず仕様の節や決定番号（#NN）を根拠にし、作品の実装から逆算しない
- 各作品は git submodule で取り込み、タグに固定する。どのタグの組み合わせで通ったかを versions.lock.md に記録する
  - iot-common-spec v0.2.5 / iot-thermal-guard-stm32（01, mcu-c-01）v0.2.0 /
    iot-modular-node-esp32（02, mcu-cpp-01）v0.1.2 / iot-control-hub-rpi（03, gw-01）v0.9.0 以降
- このリポジトリからは作品のコードを変更しない。パッチを当てて通すことも禁止
  作品側の不具合・仕様とのずれを見つけたら docs/findings.md に記録し（再現手順・根拠の節・どの作品か）、
  そのシナリオは xfail にせず止めて報告する

## 構成
- 実行環境は Linux（ローカルは Docker Compose、CI は ubuntu-latest）。Mosquitto は iot-common-spec の
  ACL 設定と gen_passwd.sh をそのまま使い、各プロセスは自分の device_id で接続する
- UART は tests/support の自前の中継（pty 2つ・固定パス）でつなぐ。断の間のバイトは捨てる。01 は IOTSPEC_UART_PATH（または引数）、03 はその作品の設定でパスを渡す
- テストは pytest（Python 3.12、uv）。MQTT の観測者は iot/v1/home/# を全部購読し、
  全メッセージを iot-common-spec の Schema で検証する。04 の代わりは iotspec のシミュレータ（role app-01）で行い、request を出す
- 刺激（温度・ボタン・センサー値）の入れ方は、各作品のホスト版がすでに持つ仕組みだけを使う。無ければ止めて報告する
- 障害の再現（回線断・応答なし・再起動）はテスト側で行う：中継を切る、SIGSTOP/SIGCONT、プロセスの kill と再起動

## フェーズ
- P1 骨組み：submodule、3作品のホスト版ビルド、Mosquitto、起動・停止スクリプト、観測者、シナリオ S1
- P2 01⇔03：S2 UART 変換、S3 UART 断と回復、S4 01 の再起動
- P3 03⇔02：S5 request→cmd→ack、S6 リースの更新と期限切れ・安全制約の優先、S7 再送と重複排除、S8 02 の再起動
- P4 CI（GitHub Actions）、docs/test-spec.md（シナリオと根拠の節の対応表）、結果の表、README
  - ruff format は P4 で、整形だけの独立したコミットとして行う（それまではかけない）

## 運用
- フェーズごとに phase-N/... ブランチ → gh pr create。マージとタグ付けは io が行う
- 各フェーズの PR では、マージ後に付けるタグと同じ版を pyproject.toml の version に書いておく（例：P2 は 0.2.0 → タグ v0.2.0）
- 仕様外の判断は docs/open-questions.md に書いて止める。共通仕様の変更が要るなら iot-common-spec への変更案として書き、ここでは吸収しない
- シナリオは決定的に。待ちは固定 sleep ではなく条件待ち（上限時間つき）。全体で 10 分以内を目安