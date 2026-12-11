# test-spec：シナリオと期待値と根拠

期待値は iot-common-spec（v0.2.7）の節・決定番号（#NN）を根拠にし、作品の実装から逆算しない（[CLAUDE.md](../CLAUDE.md)）。
仕様に定めがなく決めたものは [open-questions.md](open-questions.md) の番号（「OQ #N」）を書く。作品の設計書を根拠にしたものは作品名を書く。

## 共通の前提

| 項目 | 内容 | 根拠 |
|---|---|---|
| 観測 | 観測者が `iot/v1/home/#` を全部購読し、全メッセージを iotspec の Schema で検証する | CLAUDE.md、第1〜3章 |
| 刺激 | 作品01 は起動時の CSV、作品02 は起動時の引数（`--sim`・`--sim-fault`、時刻は起動からの秒。作品02 README「デバッグ入力」）をそのまま渡す。刺激を変えるときは起動し直す | P2 決定事項1、P3 決定事項1 |
| UART | 自前の中継（[tests/support/uart_relay.py](../tests/support/uart_relay.py)）。断の間のバイトは両方向とも捨てる。片側が閉じても相手に EOF を見せない | P2 論点1（B） |
| 障害 | 中継を切る、プロセスの kill（TERM・KILL）と起動し直し、作品02 の SIGSTOP／SIGCONT（応答なし）。作品03 は SIGSTOP しない | CLAUDE.md、P3 決定事項3・4 |
| 作品01 の SIGSTOP | 作品01 は SIGSTOP しない。v0.2.7 #63（UART に expires_at を当てない）は、作品01 のループが止まると実機の IWDG が約0.5秒（最大約1秒）で再起動して受信バッファを失うことを前提にしており、ホスト版を SIGSTOP するとこの前提にない「止まったまま CMD を溜める」状態になるため | v0.2.7 #63 |
| 出力の値 | telemetry の `actuators[]`（level・owner）で確かめる。state の actuators は min・max・max_on_s だけで値は載らない | 第3章 telemetry・state（v0.2.1）、P3 決定事項2 |
| 作品03 のルール | [config/gw-01/rules.yaml](../config/gw-01/rules.yaml)：humidity ≥ 80 が2秒 → led_grow 700、humidity_aux ≥ 80 が2秒 → pump 1000（どちらも auto、hold、lease 9秒） | P3 決定事項3 |
| gw-01 の状態ディレクトリ | `scripts/up.sh` が実行の初めに空にする。gw-01 を起動し直すシナリオ（S4b）では空にしない | P2 決定事項3 |
| 実行環境 | 手元は Docker Compose（Mosquitto と runner、Ubuntu 24.04）。CI は GitHub Actions の ubuntu-latest で、PR と main への push のたびに同じ `scripts/test.sh` で S1〜S8 を全部流す。最初に `scripts/submodules.sh check` で versions.lock.md と submodule（中のものも含む）を照合し、違えば止める | CLAUDE.md、P4 決定事項 |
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
| | | 回復時の UPSTREAM_LOST：作品01 は LOST を新しいフレーム（EVENT の次の seq、その時点の uptime_ms）で送り直してから RESTORED。MQTT にも LOST（warning）→ RESTORED が1件ずつ、seq は作品01 の EVENT の seq | v0.2.6 #54 | 合格（作品01 v0.2.1） |
| | | 回復：最初の有効なフレームで GET_STATUS → STATE で online（同じ boot_id、bridged_by）→ DEVICE_ONLINE。上限は HEARTBEAT の周期1秒＋最長8秒＋余裕。STATE を待つ間も同じ起動の telemetry は変換する | v0.2.6 #56 | 合格（作品03 v0.9.4。つないでから 0.1〜0.2秒で online。この速さだと STATE を待つ間の telemetry は来ないので、待つ間の変換は作品03 の単体・結合テストに任せる） |
| | | 断のあとも COBS・CRC で立て直す。mcu-c-01 の欠番は中継が捨てたフレームだけ | 第7章 フレーム構造、第5章 欠損 | 合格 |
| S4 作品01 の再起動 | [test_s4_mcu_restart.py](../tests/test_s4_mcu_restart.py) | 0.5秒の停止（power_on、別の CSV）：offline にならない。新しい boot_id の online → BOOT（power_on）、seq は数え直し、温度は新しい CSV | 第7章（3秒で offline・STATE待ち・seq）、第3章 seq、OQ #4、P2 決定事項2 | 合格 |
| | | 6秒の停止（watchdog）：3秒＋余裕で offline（止める前の boot_id、bridged_by）と DEVICE_OFFLINE → 新しい boot_id の online → BOOT（watchdog）と DEVICE_ONLINE | 同上、第5章 offline の seq、作品01 README（MCU_C_01_RESET_REASON） | 合格 |
| | | mcu-c-01 に欠番がない。online の boot_id が3つ | 第5章 | 合格 |
| S4b gw-01 の再起動 | [test_s4b_gw_restart.py](../tests/test_s4b_gw_restart.py) | SIGKILL：LWT（gw-01 の offline）。mcu-c-01 の最後の state は bridged_by gw-01（受信側は状態不明）。止まっている間 mcu-c-01 名義の電文は出ない。起動し直すと online → BOOT（watchdog、platform_reason same_os_boot）を1回 | 第2章 state（LWT）、第5章 bridged_by（v0.2.1）、第6章 BOOT（v0.2.5）、作品03 詳細設計 第4章 | 合格 |
| | | SIGTERM：BOOT は software（clean_shutdown_marker） | 同上 | 合格 |
| | | mcu-c-01 が online に戻る：作品01 の最初のフレームで GET_STATUS → STATE。上限は gw-01 が UART を開いてから HEARTBEAT の周期1秒＋最長8秒＋余裕 | 第7章 STATE待ち、v0.2.6 #56 | 合格（約0.6秒） |
| | | 作品01 は動き続け（boot_id 1つ）、上位の途絶が10秒未満なので UPSTREAM_LOST を送らない。mcu-c-01 の欠番は再起動の窓の中だけ | 作品01 FR-14、第7章 STATE待ち、第5章 | 合格 |
| | | 再起動の前に指令がある形：gw-01 は最初の CMD（GET_STATUS）より前に HEARTBEAT（uptime_ms が前の起動より小さい）を送る。前の起動と同じ cmd_ref の GET_STATUS に STATE が返り、同じ cmd_ref の SET_FAN_OVERRIDE（700）も実行される（cmd/ack の applied 700、作品01 のファンが 700） | v0.2.6 #57 | 合格（作品01 v0.2.1・作品03 v0.9.4） |
| S5 request → cmd → ack | [test_s5_request_cmd_ack.py](../tests/test_s5_request_cmd_ack.py) | app-01 の request（manual、fan_main 300、lease_s 9）→ cmd（priority manual、同じ op・args・lease_s、origin request）1回 → cmd/ack（done、applied 300、limited false）→ request/ack accepted → done（cmd_id は cmd のもの） | 第3章 request・cmd・cmd/ack、第4章 | 合格 |
| | | telemetry の actuators で fan_main が 300・owner manual | 第3章 telemetry の owner（v0.2.1）、P3 決定事項2 | 合格 |
| | | 同じ request_id の送り直し：done と同じ cmd_id が返り、cmd は1回だけ | 第4章（request_id を1時間記憶） | 合格 |
| | | request のリースは受信時刻＋lease_s で切れ、fan_main は 0・none に戻る（要求元の送り直しによる更新は S6 で確かめる） | 第4章 リース | 合格（ack から約 9.9秒。telemetry の周期の分遅れて見える） |
| | | max_on_s（30秒）を超える lease_s の pump：cmd/ack に limited true と applied。release で 0 | 第4章 リース（安全制約が優先）、profiles/mcu-cpp-01.yaml | 合格 |
| S6 リースと調停 | [test_s6_lease_arbitration.py](../tests/test_s6_lease_arbitration.py) | ルールの hold：作品03 は lease_s/3（3秒）ごとに新しい cmd_id で送り直し、その間 led_grow は 700・auto | 第4章 リース | 合格 |
| | | auto の制御中の schedule の request は rejected（lower_priority） | 第3章 request/ack の reason、第4章 優先度 | 合格 |
| | | manual（lease 4秒）が上書きし、その期限のあと作品03 がルールの指令を引き継いで 700・auto に戻す | 第4章 優先度、作品03 open-questions #24 | 合格 |
| | | 高温インターロック中の fan_main 300：cmd/ack は limited true・applied 1000、owner interlock | 第4章 優先度（interlock が最上位）、作品02 #20・#21 | 合格 |
| | | 土壌水分センサーの故障中の pump：cmd/ack rejected（unsafe）、request/ack failed（unsafe） | 作品02 #23、作品03 open-questions #22 | 合格 |
| | | 条件が外れたら RULE_CLEARED と release、led_grow は 0・none、そのあと更新はない | 作品03 基本設計 第6章 | 合格 |
| | | app-01 が新しい request_id で lease_s/3（3秒）ごとに4回送り直す：作品03 はそれぞれを新しい cmd_id の cmd（manual、lease 9）にし、led_grow は最初のリースの期限を越えて 400・manual のまま。送り直しをやめると作品03 は更新せず、最後の cmd/ack から lease_s で 0・none に戻る | 第4章 リース、v0.2.7 #59、OQ #7 | 合格（約18.7秒保ち、送り直しをやめて約9.5〜9.7秒で戻る。2026-12-11 の3回） |
| S6b ポンプの安全制約 | [test_s6b_pump_safety.py](../tests/test_s6b_pump_safety.py) | ルールで pump 1000（done、limited false）→ 30秒で INTERLOCK_ACTIVE（pump、max_on_s）、出力 0・interlock | 第4章 リース（安全制約はリースより常に優先）、作品02 #17・#24 | 合格（約 30.0秒） |
| | | 止めたあとの更新は ack が done・limited true・applied 0 で、再開しない | 作品02 #17・#20、詳細設計 第8章 | 合格 |
| | | 条件が外れたら release（done） | 作品03 基本設計 第6章 | 合格 |
| S7 再送と重複排除 | [test_s7_retry_dedup.py](../tests/test_s7_retry_dedup.py) | 作品02 を 3秒 SIGSTOP：作品03 は同じ cmd_id で2秒ごとに再送、作品02 は1回だけ実行（ログの duplicate）、cmd/ack の payload は全部同じでエンベロープの seq は別、request/ack の done は1回。offline にならない | 第4章 区間ごとの約束・重複排除、作品02 #28 | 合格 |
| | | 作品02 を 20秒 SIGSTOP（keepalive 10秒の1.5倍で LWT）：cmd に expires_at＝最初の送信＋10秒（再送も同じ cmd_id・同じ値）、再送3回のあと request/ack failed（target_offline）は最初の送信から12秒より前に来ない（作品03 のエンベロープの ts で比べる）、COMMAND_FAILED（timeout）、約15秒で LWT の offline と DEVICE_OFFLINE、offline の間の request は rejected（target_offline）で cmd を作らない、SIGCONT のあと online と DEVICE_ONLINE | 第4章、v0.2.6 #55、v0.2.7 #60、第2章 state（LWT）、作品03 #22・#25 | 合格（failed は作品03 の時刻で最初の送信から 12.001〜12.077秒、作品03 v0.9.6。v0.9.5 では 11.995秒が出た：findings F2） |
| | | ソケットに溜まっていた cmd は SIGCONT のあと expires_at を過ぎて届くので実行されない：作品02 は rejected（expired）（ログの ack、重複も同じ）、led_grow は 500 にならない | 第3章、第4章「指令の期限と、失敗と返したあとの実行」、v0.2.7 #60、OQ #8 | 合格（作品02 v0.1.4・作品03 v0.9.6。作品03 v0.9.4 では led_grow 500・manual で実行されていた） |
| S8 作品02 の再起動 | [test_s8_mcu_cpp_restart.py](../tests/test_s8_mcu_cpp_restart.py) | (a) SIGKILL してすぐ起動（power_on）、(b) SIGKILL → LWT・DEVICE_OFFLINE → 5秒おいて起動（watchdog）。どちらも：LWT の offline（止める前の boot_id）、DEVICE_OFFLINE → DEVICE_ONLINE、新しい boot_id の online → BOOT を1回（reset_reason は MCU_CPP_01_RESET_REASON）、state・event の seq は 0 から | 第2章 state、第3章 seq、第6章 BOOT、v0.2.6 #58、作品02 README | 合格 |
| | | 作品02 は 0 から始め、再起動の前の manual のリース（fan_main 300、lease 60秒）は戻らない：fan_main は 0・none | 作品02 基本設計（起動直後は全アクチュエーター停止）、第4章 リース、v0.2.7 #59（作品03 は request のリースを更新しない） | 合格 |
| | | ルールの hold は作品03 の次の更新で戻る：online から 3秒＋telemetry の周期＋余裕のうちに led_grow 700・auto | 第4章 リース | 合格（(a) 約1秒、(b) 約3秒。(b) では offline の間、作品03 は更新を送らない：記録のみ） |

## 仕様の対象だが、このリポジトリでは確かめないもの

| 項目 | 理由 | どこで確かめるか |
|---|---|---|
| gw-01 の BOOT の `power_on`（`new_os_boot`：OS の再起動） | コンテナの OS の boot_id は Docker のホスト（VM）のカーネルのもので、コンテナを作り直しても変わらず、作れない（P2 決定事項3） | 作品03 の単体テスト（`unit/test_boot.cpp` の ResetReason.*）と fault-systemd |
| 作品01 の `pin`・`brownout`・`low_power` のリセット要因 | 変換は値の対応表の全行を作品03 の単体テストとゴールデンで確かめている。ここでは power_on と watchdog の2つを通しで確かめる（P2 決定事項2） | 作品01・作品03 の単体テスト |

## 計測

シナリオごとの実測値（offline までの秒数、再送の間隔、online に戻るまでの秒数など）は実行のたびに `logs/report-<シナリオ>.json` に残す。
