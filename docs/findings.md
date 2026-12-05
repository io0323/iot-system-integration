# findings

結合テストで見つけた、作品側の不具合・仕様とのずれ。再現手順・根拠の節・どの作品かを書く。
該当するシナリオは xfail にせず、止めて報告する。

| # | 日付 | 作品 | 内容 | 根拠 | 再現 | 状態 |
|---|---|---|---|---|---|---|
| F1 | 2026-12-05 | 作品03（gw-01）v0.9.2 | gw-01 が自分の BOOT event を発行しない。起動から30秒、gw-01 名義の event は1件も来ない（観測した gw-01 の event は停止時の DEVICE_OFFLINE だけ）。作品03 の docs/open-questions.md #61 にも「gw-01 が BOOT・reset_reason を発行しない」とある | spec.md 第6章 BOOT の行（発行元「全て」）、v0.2.5 #51（リセット要因の原則を「作品03自身にも当てる」） | `scripts/test.sh tests/test_s1_startup.py -k "boot_event_arrives and gw-01"`。観測は logs/observed-s1_startup.jsonl | 解決（v0.9.3 で解決。2026-12-05）：作品03 PR #11 で gw-01 が state(online) のあとに BOOT を1回出すようになり、S1 は全部合格（`test_boot_event_arrives[gw-01]`・`test_gw_01_boot_after_online_once`） |
