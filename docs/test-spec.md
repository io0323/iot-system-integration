# test-spec：シナリオと期待値と根拠

期待値は iot-common-spec（v0.2.6）の節・決定番号（#NN）を根拠にし、作品の実装から逆算しない（[CLAUDE.md](../CLAUDE.md)）。
仕様に定めがなく決めたものは [open-questions.md](open-questions.md) の番号（「OQ #N」）を書く。作品の設計書を根拠にしたものは作品名を書く。

## 共通の前提

| 項目 | 内容 | 根拠 |
|---|---|---|
| 観測 | 観測者が `iot/v1/home/#` を全部購読し、全メッセージを iotspec の Schema で検証する | CLAUDE.md、第1〜3章 |
| 刺激 | 作品01・02 の起動時の入力（時刻つきの CSV）だけで入れる。刺激を変えるときは別の CSV で起動し直す | P2 決定事項1 |
| UART | 自前の中継（[tests/support/uart_relay.py](../tests/support/uart_relay.py)）。断の間のバイトは両方向とも捨てる。片側が閉じても相手に EOF を見せない | P2 論点1（B） |
| 障害 | 中継を切る、プロセスの kill（TERM・KILL）と起動し直し | CLAUDE.md |
| gw-01 の状態ディレクトリ | `scripts/up.sh` が実行の初めに空にする。gw-01 を起動し直すシナリオ（S4b）では空にしない | P2 決定事項3 |
| 待ち | 固定の sleep ではなく条件待ち（上限つき）。固定の時間で待つのは刺激そのものの長さ（断・停止の秒数）だけ | CLAUDE.md |

どのシナリオでも、最後に次を確かめる：全メッセージが Schema に適合し、トピックの `{device_id}`・kind とエンベロープが合う（第1〜3章。cmd・request/ack のトピックは宛先、発信元は gw-01。第2章の表）／
`(device_id, boot_id, kind, seq)` の重複がなく seq が増える（第3章 seq、第5章 重複。offline の state は外す、v0.2.1）／Mosquitto の ACL の拒否がない（第8章）。

## シナリオ

| シナリオ | テスト | 期待値 | 根拠 | 状態 |
|---|---|---|---|---|
| S1 起動とつながり | [test_s1_startup.py](../tests/test_s1_startup.py) | 3台の state が online、channels・actuators がプロファイルどおり | 第2章 state、第7章 変換の決め事（v0.2.1）、profiles/ | 合格 |
| | | 3台の BOOT。boot_id は同じ起動の online の state と同じ | 第6章 BOOT（発行元「全て」）、#51、第3章 boot_id | 合格 |
| | | mcu-c-01：UART で STATE → BOOT、MQTT でも online → BOOT。detail は `{"reset_reason"}` だけ（UART の from の変換） | 第7章 STATE待ち（v0.2.1）、#38、#52 | 合格 |
| | | mcu-cpp-01 の BOOT の platform_reason が gw-01 の履歴にも残る | #52 | 合格 |
| | | telemetry がプロファイルの周期で届く | profiles/ の period_ms、第7章 | 合格 |
| | | gw-01 の BOOT は online のあとに1回、reset_reason power_on（状態ディレクトリが空 → 初回） | 第6章、#51、OQ #1、作品03 詳細設計 第4章 | 合格 |
| S2 UART の変換 | [test_s2_uart_conversion.py](../tests/test_s2_uart_conversion.py) | request（manual、fan_main 400、lease）→ UART の CMD 1回（ttl_s、duty）→ ACK → cmd/ack（done、applied）と request/ack（done）。cmd/ack の seq は ACK の seq | 第4章、第7章 seq・applied（v0.2.2） | 合格 |
| | | DIAG・HEARTBEAT・GET_DIAG の ACK は MQTT に出ない（DIAG は gw-01 の履歴に残る） | 第7章、#37 | 合格 |
| | | 閾値（45℃・60℃）で THRESHOLD_EXCEEDED（warning → critical）、STATE_CHANGED（detail の状態名）。UART のコードと MQTT のコードが seq で対応 | 第7章 値の対応表、作品01 の閾値（warn 45・crit 60・ヒステリシス 3） | 合格 |
| | | 定期の STATE（60秒）が state（seq+1、mode は直近の状態名）になる | 第7章 変換で失わない情報、変換の決め事 | 合格 |
| | | telemetry の temp_board が CSV の温度と ±1 LSB の量子化の幅で一致 | 第7章 数値の変換、作品01 詳細設計 第3章、P2 の決定 | 合格 |
| | | 作品01 が送った TELEMETRY・EVENT・STATE・ACK が、同じ seq で1回ずつ変換される | 第7章 seq（v0.2.1）、#37 | 合格 |
| S3 UART の断と回復 | [test_s3_uart_outage.py](../tests/test_s3_uart_outage.py) | 短い断 1.5秒：offline にならない | 第7章（3秒で offline）、OQ #4 | 合格 |
| | | 長い断 15秒：3秒＋余裕で offline（bridged_by、DEVICE_OFFLINE）。作品01 は最後の HEARTBEAT から10秒で手動指定を解除し UPSTREAM_LOST（線の上で失われる）。断の1秒後の request は再送（2秒×3回、同じ cmd_ref）を使い切って failed（target_offline）、COMMAND_FAILED の reason は timeout。断の6秒後の request は rejected（target_offline） | 第7章、第4章、作品01 FR-14、作品03 #22・#25、v0.2.6 #55、OQ #3・#4 | 合格 |
| | | 回復時の UPSTREAM_LOST：作品01 は LOST を新しいフレーム（EVENT の次の seq、その時点の uptime_ms）で送り直してから RESTORED。MQTT にも LOST（warning）→ RESTORED が1件ずつ、seq は作品01 の EVENT の seq | v0.2.6 #54 | 合格（作品01 v0.2.1。v0.9.3 との組み合わせで、online の確認の前の段まで） |
| | | 回復：最初の有効なフレームで GET_STATUS → STATE で online（同じ boot_id、bridged_by）→ DEVICE_ONLINE。上限は HEARTBEAT の周期1秒＋最長8秒＋余裕。STATE を待つ間も同じ起動の telemetry は変換する | v0.2.6 #56 | **停止**：作品03 v0.9.3 は #56 より前の版で、次の定期 STATE まで offline のまま。作品03 v0.9.4 を待つ。xfail にしない |
| | | 断のあとも COBS・CRC で立て直す。mcu-c-01 の欠番は中継が捨てたフレームだけ | 第7章 フレーム構造、第5章 欠損 | 合格 |
| S4 作品01 の再起動 | [test_s4_mcu_restart.py](../tests/test_s4_mcu_restart.py) | 0.5秒の停止（power_on、別の CSV）：offline にならない。新しい boot_id の online → BOOT（power_on）、seq は数え直し、温度は新しい CSV | 第7章（3秒で offline・STATE待ち・seq）、第3章 seq、OQ #4、P2 決定事項2 | 合格 |
| | | 6秒の停止（watchdog）：3秒＋余裕で offline（止める前の boot_id、bridged_by）と DEVICE_OFFLINE → 新しい boot_id の online → BOOT（watchdog）と DEVICE_ONLINE | 同上、第5章 offline の seq、作品01 README（MCU_C_01_RESET_REASON） | 合格 |
| | | mcu-c-01 に欠番がない。online の boot_id が3つ | 第5章 | 合格 |
| S4b gw-01 の再起動 | [test_s4b_gw_restart.py](../tests/test_s4b_gw_restart.py) | SIGKILL：LWT（gw-01 の offline）。mcu-c-01 の最後の state は bridged_by gw-01（受信側は状態不明）。止まっている間 mcu-c-01 名義の電文は出ない。起動し直すと online → BOOT（watchdog、platform_reason same_os_boot）を1回 | 第2章 state（LWT）、第5章 bridged_by（v0.2.1）、第6章 BOOT（v0.2.5）、作品03 詳細設計 第4章 | 合格 |
| | | SIGTERM：BOOT は software（clean_shutdown_marker） | 同上 | 合格 |
| | | mcu-c-01 が online に戻る：作品01 の最初のフレームで GET_STATUS → STATE。上限は gw-01 が UART を開いてから HEARTBEAT の周期1秒＋最長8秒＋余裕 | 第7章 STATE待ち、v0.2.6 #56 | 合格（約0.6秒） |
| | | 作品01 は動き続け（boot_id 1つ）、上位の途絶が10秒未満なので UPSTREAM_LOST を送らない。mcu-c-01 の欠番は再起動の窓の中だけ | 作品01 FR-14、第7章 STATE待ち、第5章 | 合格 |
| | | 再起動の前に指令がある形：gw-01 は最初の CMD（GET_STATUS）より前に HEARTBEAT（uptime_ms が前の起動より小さい）を送る。前の起動と同じ cmd_ref の GET_STATUS に STATE が返り、同じ cmd_ref の SET_FAN_OVERRIDE（700）も実行される（cmd/ack の applied 700、作品01 のファンが 700） | v0.2.6 #57 | 合格（作品01 v0.2.1・作品03 v0.9.3） |

## 仕様の対象だが、このリポジトリでは確かめないもの

| 項目 | 理由 | どこで確かめるか |
|---|---|---|
| gw-01 の BOOT の `power_on`（`new_os_boot`：OS の再起動） | コンテナの OS の boot_id は Docker のホスト（VM）のカーネルのもので、コンテナを作り直しても変わらず、作れない（P2 決定事項3） | 作品03 の単体テスト（`unit/test_boot.cpp` の ResetReason.*）と fault-systemd |
| 作品01 の `pin`・`brownout`・`low_power` のリセット要因 | 変換は値の対応表の全行を作品03 の単体テストとゴールデンで確かめている。ここでは power_on と watchdog の2つを通しで確かめる（P2 決定事項2） | 作品01・作品03 の単体テスト |

## 計測

シナリオごとの実測値（offline までの秒数、再送の間隔、online に戻るまでの秒数など）は実行のたびに `logs/report-<シナリオ>.json` に残す。
