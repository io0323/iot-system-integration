# findings

結合テストで見つけた、作品側の不具合・仕様とのずれ。再現手順・根拠の節・どの作品かを書く。
該当するシナリオは xfail にせず、止めて報告する。

| # | 日付 | 作品 | 内容 | 根拠 | 再現 | 状態 |
|---|---|---|---|---|---|---|
| F1 | 2026-12-05 | 作品03（gw-01）v0.9.2 | gw-01 が自分の BOOT event を発行しない。起動から30秒、gw-01 名義の event は1件も来ない（観測した gw-01 の event は停止時の DEVICE_OFFLINE だけ）。作品03 の docs/open-questions.md #61 にも「gw-01 が BOOT・reset_reason を発行しない」とある | spec.md 第6章 BOOT の行（発行元「全て」）、v0.2.5 #51（リセット要因の原則を「作品03自身にも当てる」） | `scripts/test.sh tests/test_s1_startup.py -k "boot_event_arrives and gw-01"`。観測は logs/observed-s1_startup.jsonl | 解決（v0.9.3 で解決。2026-12-05）：作品03 PR #11 で gw-01 が state(online) のあとに BOOT を1回出すようになり、S1 は全部合格（`test_boot_event_arrives[gw-01]`・`test_gw_01_boot_after_online_once`） |
| F2 | 2026-12-10 | 作品03（gw-01）v0.9.5 | 再送を使い切った MQTT の cmd の request/ack failed（target_offline）が、作品03 自身の時刻で「expires_at＋2秒」（＝最初の送信＋12秒）より 5 ms 早く出た。S1〜S8 を3回流した3回目の S7 長い停止で、最初の cmd のエンベロープの ts 08:42:04.939Z、expires_at 08:42:14.939Z（ちょうど＋10秒）、failed の request/ack のエンベロープの ts 08:42:16.934Z（expires_at から 1.995秒、最初の送信から 11.995秒）。1・2回目は 12.005秒・12.003秒で、単独で流したときは 12.006秒。観測者の受信時刻では3回とも 11.97秒（受信のゆらぎ）。作品03 は TIMED_OUT を steady clock の first_sent_at（transmit_mqtt に渡された now）＋12秒で決め、expires_at はその時点の system_now()＋10秒で作る（CommandManager.cpp の transmit_mqtt・mqtt_deadline）。2つの時刻の取り方の違いの分だけ、TIMED_OUT が expires_at＋2秒より前になりうると推定（作品のコードは変えていないので、原因は確かめていない） | spec.md 第4章「指令の期限と、失敗と返したあとの実行」：「03は、ackが来ないまま expires_at＋2秒（最初の送信＋12秒）を過ぎてから TIMED_OUT とし」、v0.2.7 #60 | `scripts/test.sh tests/test_s7_retry_dedup.py -k long_stop`（3回に1回ほど、5 ms 前後早く出る）。観測は logs/observed-s7_retry_dedup.jsonl（cmd の ts・expires_at と、failed の request/ack の ts を比べる） | **未対応**（2026-12-10）。S7 の「failed は最初の送信から12秒より前に来ない」を止めて報告。ずれは数 ms で余裕2秒に比べて小さいが、許容の幅を決めるのは仕様側（xfail にしない） |
