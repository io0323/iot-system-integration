"""S2 UART の変換：作品01 の UART フレームが、作品03 の変換を経て mcu-c-01 名義の MQTT 電文になる。

刺激は作品01 のシナリオ CSV（時刻は作品01 の起動からの ms。P2 決定事項1）。期待値は CSV の時刻と温度から組み立てる。
根拠は iot-common-spec v0.2.5 の第3・4・7章と決定番号、作品01 の詳細設計（しきい値・量子化の式）。

タイムライン（作品01 の起動からの秒）：
  0〜30   25℃（NORMAL）。ここで app-01 から request（fan_main 400、lease 20秒）と、gwctl diag（GET_DIAG）
  30〜31  47℃ へ上げ、45 まで 47℃（≥ warn 45℃ が1秒で WARNING）
  45〜46  62℃ へ上げ、以後 62℃（≥ crit 60℃ が1秒で CRITICAL）
  60      2回目の STATE（60秒ごと）
"""

from __future__ import annotations

from typing import Any

from tests.conftest import Running
from tests.support.app01 import send_request
from tests.support.checks import (
    GATEWAY,
    MCU_STATES,
    UART_DEVICE,
    UART_EVENT_CODE,
    UART_KIND,
    UART_OP_GET_DIAG,
    UART_OP_SET_FAN_OVERRIDE,
    UART_SEVERITY,
    UART_STATUS,
    acl_denials,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    events,
    live,
    quantization_width,
    states,
    uart_rows,
    wait_boot,
    wait_final_request_ack,
    wait_online,
    wait_record,
)
from tests.support.observer import Record, by_kind

LOG = "mcu-c-01.jsonl"
MCU_C_01_SCENARIO = """t_ms,temp_c,event
0,25.0,
30000,25.0,
31000,47.0,
45000,47.0,
46000,62.0,
"""
# 温度が一定の区間（作品01 の uptime_ms。フィルタ（メディアン5点＋移動平均8点、作品01 詳細設計 第3章）が落ち着くまで
# 2秒あけ、次の変化の手前で終える）→ CSV の温度
STEADY = ((2_000, 30_000, 25.0), (33_000, 45_000, 47.0), (48_000, 10**9, 62.0))
WARN_C, CRIT_C = 45.0, 60.0  # 作品01 config/thresholds.h（README「状態遷移」）
FAN_LEVEL = 400
LEASE_S = 20
STATE_PERIOD_S = 60  # 第7章「以後60秒ごとにも送る」
REQUEST_TIMEOUT_S = 15.0


def tx(running: Running, frame_type: str | None = None) -> list[dict[str, Any]]:
    return uart_rows(running, LOG, "tx", frame_type)


def rx(running: Running, frame_type: str | None = None) -> list[dict[str, Any]]:
    return uart_rows(running, LOG, "rx", frame_type)


def mcu(records: list[Record], kind: str) -> list[Record]:
    return list(by_kind(live(records), UART_DEVICE, kind))


def test_request_to_mcu_c_01_becomes_cmd_and_ack(running: Running, broker: Any) -> None:
    """app-01 の request（set_actuator fan_main）→ UART の CMD SET_FAN_OVERRIDE → ACK → mcu-c-01 の cmd/ack と
    request/ack（第3・4章、第7章：op の対応はプロファイル、ttl_s はリース秒数、applied は #44）。"""
    wait_online(running, UART_DEVICE)
    wait_boot(running, UART_DEVICE)
    request_id = send_request(
        broker,
        {
            "kind": "manual",
            "target": UART_DEVICE,
            "op": "set_actuator",
            "args": {"id": "fan_main", "level": FAN_LEVEL},
            "lease_s": LEASE_S,
        },
    )
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    statuses = [a.payload["status"] for a in acks]
    assert statuses[-1] == "done", [a.to_json() for a in acks]
    assert set(statuses) <= {"accepted", "done"} and statuses.index("done") == len(statuses) - 1, (
        statuses
    )
    cmd_id = acks[-1].payload["cmd_id"]
    assert all(a.payload.get("cmd_id") == cmd_id for a in acks), [a.to_json() for a in acks]
    # mcu-c-01 名義の cmd/ack（UART の ACK から gw-01 が作る）
    ack = wait_record(
        running,
        lambda rs: [r for r in mcu(rs, "cmd/ack") if r.payload.get("cmd_id") == cmd_id],
        REQUEST_TIMEOUT_S,
        "mcu-c-01 の cmd/ack",
    )
    assert ack.payload["status"] == "done", ack.to_json()
    assert ack.payload.get("limited") is False, ack.to_json()
    assert ack.payload.get("applied") == {"level": FAN_LEVEL}, ack.to_json()
    # UART 側：CMD（SET_FAN_OVERRIDE、ttl_s = lease_s、duty_pm = level）と ACK（done）
    cmds = [r for r in rx(running, "CMD") if int(r["fields"]["op"]) == UART_OP_SET_FAN_OVERRIDE]
    assert len(cmds) == 1, cmds  # 再送なし（ACK が2秒以内に返る）
    assert int(cmds[0]["fields"]["ttl_s"]) == LEASE_S, cmds
    assert bytes.fromhex(cmds[0]["fields"]["args"]) == FAN_LEVEL.to_bytes(2, "little"), (
        cmds
    )  # duty_pm:u16
    uart_acks = [
        r for r in tx(running, "ACK") if r["fields"]["cmd_ref"] == cmds[0]["fields"]["cmd_ref"]
    ]
    assert [UART_STATUS[int(a["fields"]["status"])] for a in uart_acks] == ["done"], uart_acks
    assert ack.message is not None and int(ack.message["seq"]) == int(uart_acks[0]["seq"])
    running.report["request"] = {"statuses": statuses, "cmd_ref": cmds[0]["fields"]["cmd_ref"]}


def test_diag_and_heartbeat_do_not_appear_on_mqtt(running: Running) -> None:
    """HEARTBEAT はエンベロープを作らず（第7章）、DIAG と GET_DIAG の ACK は MQTT に変換しない（v0.2.2 #37）。"""
    wait_online(running, UART_DEVICE)
    acks_before = len(mcu(running.observer.records, "cmd/ack"))
    reply = running.system.gwctl("diag", UART_DEVICE)
    assert reply.get("ok"), reply

    def diag_answered() -> bool:
        get_diag = [r for r in rx(running, "CMD") if int(r["fields"]["op"]) == UART_OP_GET_DIAG]
        return bool(get_diag) and any(
            a["fields"]["cmd_ref"] == get_diag[-1]["fields"]["cmd_ref"] for a in tx(running, "ACK")
        )

    running.observer.wait_for(
        lambda _rs: diag_answered(), 10, "作品01 が GET_DIAG に DIAG → ACK を返す"
    )
    assert tx(running, "DIAG"), "作品01 のログに DIAG の送信がない"
    assert tx(running, "HEARTBEAT") and rx(running, "HEARTBEAT"), "HEARTBEAT の送受信がない"
    # DIAG の ACK のあと少し観測を続けても、mcu-c-01 名義の cmd/ack は増えない
    last = running.observer.records[-1].received_mono if running.observer.records else 0.0
    running.observer.wait_for(
        lambda rs: [r for r in mcu(rs, "telemetry") if r.received_mono > last + 2],
        10,
        "2秒以上あとの telemetry",
    )
    assert len(mcu(running.observer.records, "cmd/ack")) == acks_before
    kinds = {r.topic_kind for r in live(running.observer.records) if r.topic_device == UART_DEVICE}
    assert kinds <= {"telemetry", "event", "state", "cmd/ack"}, kinds


def test_threshold_events_have_the_right_codes(running: Running) -> None:
    """CSV で温度をしきい値の上に動かすと、NORMAL→WARNING（warning）、WARNING→CRITICAL（critical）の
    THRESHOLD_EXCEEDED が MQTT の event になる（第7章 v0.2.2「状態遷移とEVENT」、#41）。"""
    critical = wait_record(
        running,
        lambda rs: [
            r
            for r in events(rs, UART_DEVICE, "THRESHOLD_EXCEEDED")
            if r.payload.get("severity") == "critical"
        ],
        70,
        "CRITICAL の THRESHOLD_EXCEEDED",
    )
    exceeded = events(running.observer.records, UART_DEVICE, "THRESHOLD_EXCEEDED")
    assert [(e.payload["severity"], e.payload["detail"]) for e in exceeded] == [
        ("warning", {"from_state": "NORMAL", "to_state": "WARNING"}),
        ("critical", {"from_state": "WARNING", "to_state": "CRITICAL"}),
    ], [e.to_json() for e in exceeded]
    assert exceeded[0].payload["value"] >= WARN_C and critical.payload["value"] >= CRIT_C
    assert all(e.payload.get("channel") == "temp_board" for e in exceeded)
    # 起動時の INIT → NORMAL は STATE_CHANGED（info）
    changed = events(running.observer.records, UART_DEVICE, "STATE_CHANGED")
    assert [(e.payload["severity"], e.payload["detail"]) for e in changed] == [
        ("info", {"from_state": "INIT", "to_state": "NORMAL"})
    ], [e.to_json() for e in changed]
    # UART の EVENT（作品01 のログ）と MQTT の event が seq で1対1に対応し、code・severity・状態名が表どおり
    by_seq = {
        int(r.message["seq"]): r for r in events(running.observer.records, UART_DEVICE) if r.message
    }
    for row in tx(running, "EVENT"):
        f = row["fields"]
        record = by_seq.get(int(row["seq"]))
        assert record is not None, f"UART の EVENT seq {row['seq']} が MQTT にない"
        assert record.payload["code"] == UART_EVENT_CODE[int(f["code"])], record.to_json()
        assert record.payload["severity"] == UART_SEVERITY[int(f["severity"])], record.to_json()
        if int(f["code"]) != 1:  # BOOT 以外は from・to を状態名で（v0.2.1）
            assert record.payload["detail"] == {
                "from_state": MCU_STATES[int(f["from"])],
                "to_state": MCU_STATES[int(f["to"])],
            }, record.to_json()


def test_periodic_state_is_reflected(running: Running) -> None:
    """作品01 は60秒ごとに STATE を送り（第7章）、gw-01 が mcu-c-01 の state（retain、bridged_by）にする。
    mode は直近の TELEMETRY の状態名（第7章 v0.2.1「デバイスプロファイル」）で、この時点では CRITICAL。"""
    first = wait_online(running, UART_DEVICE)
    second = wait_record(
        running,
        lambda rs: [r for r in states(rs, UART_DEVICE, "online") if r.index > first.index],
        STATE_PERIOD_S + 15,
        "60秒後の2回目の state",
    )
    assert first.message and second.message
    assert second.message["boot_id"] == first.message["boot_id"]
    assert second.message["seq"] == first.message["seq"] + 1
    assert second.payload.get("bridged_by") == GATEWAY
    assert second.payload.get("mode") == "CRITICAL", second.to_json()
    interval = second.received_mono - first.received_mono
    assert abs(interval - STATE_PERIOD_S) < 2, interval
    frames = tx(running, "STATE")
    assert (
        len(frames) >= 2
        and abs(frames[1]["t_ms"] - frames[0]["t_ms"] - STATE_PERIOD_S * 1000) <= 100
    ), frames[:2]
    running.report["state_interval_s"] = round(interval, 2)


def test_telemetry_values_match_the_csv(running: Running) -> None:
    """mcu-c-01 の telemetry の temp_board が CSV の温度と量子化の幅で一致する（第7章「数値の変換」：
    temp_c100 ÷ 100。幅は作品01 詳細設計 第3章の式から ±1 LSB 分。P2 の決定）。uptime_ms で CSV の時刻と突き合わせる。"""
    checked: dict[float, int] = {}
    worst: dict[float, float] = {}
    for record in mcu(running.observer.records, "telemetry"):
        assert record.message is not None
        uptime = int(record.message["uptime_ms"])
        temp = next((t for lo, hi, t in STEADY if lo <= uptime < hi), None)
        if temp is None:
            continue
        reading = next(r for r in record.payload["readings"] if r["channel"] == "temp_board")
        assert reading["unit"] == "degC" and reading["quality"] == "good", record.to_json()
        error = abs(reading["value"] - temp)
        assert error <= quantization_width(temp), (temp, reading, quantization_width(temp))
        checked[temp] = checked.get(temp, 0) + 1
        worst[temp] = max(worst.get(temp, 0.0), error)
    assert set(checked) == {25.0, 47.0, 62.0} and all(n >= 5 for n in checked.values()), checked
    running.report["telemetry_checked"] = {str(k): v for k, v in checked.items()}
    running.report["telemetry_max_error_c"] = {str(k): round(v, 4) for k, v in worst.items()}
    running.report["quantization_width_c"] = {
        str(t): round(quantization_width(t), 4) for t in (25.0, 47.0, 62.0)
    }


def test_every_uart_frame_is_converted_once(running: Running) -> None:
    """作品01 が送った TELEMETRY・EVENT・STATE・ACK が、同じ seq の mcu-c-01 の telemetry・event・state・cmd/ack に
    1回ずつなる（第7章「seq」：UART の seq をそのまま使う。#37：GET_DIAG の ACK だけは変換しない）。"""
    rows = tx(running)
    cutoff = rows[-1]["t_ms"] - 3_000  # 観測の終わり際に送られたものは、まだ届いていないことがある
    get_diag_refs = {
        r["fields"]["cmd_ref"]
        for r in rx(running, "CMD")
        if int(r["fields"]["op"]) == UART_OP_GET_DIAG
    }
    for frame_type, kind in UART_KIND.items():
        sent = {
            int(r["seq"])
            for r in tx(running, frame_type)
            if r["t_ms"] <= cutoff
            and not (frame_type == "ACK" and r["fields"]["cmd_ref"] in get_diag_refs)
        }
        seen = [int(r.message["seq"]) for r in mcu(running.observer.records, kind) if r.message]
        if kind == "state":
            seen = [
                int(r.message["seq"])
                for r in states(running.observer.records, UART_DEVICE, "online")
                if r.message
            ]
        assert len(seen) == len(set(seen)), (kind, seen)
        assert sent <= set(seen), (kind, sorted(sent - set(seen)))
        assert set(seen) <= {int(r["seq"]) for r in tx(running, frame_type)}, kind


def test_seq_increases_without_gaps_and_all_messages_conform(running: Running) -> None:
    """MQTT 上の mcu-c-01 の seq が kind ごとに単調に増え、欠番がない（第3章 seq、第5章 欠損）。
    あわせて全メッセージが Schema に適合し、ACL の拒否がない（第1〜3章、第8章）。"""
    running.report["observed_messages"] = assert_schema_and_topics(running.observer.records)
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    mcu_gaps = {k: v for k, v in gaps.items() if k.startswith(UART_DEVICE + "/")}
    assert not mcu_gaps, mcu_gaps
    assert not acl_denials(running.system.mosquitto_log())
