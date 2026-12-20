"""S5 request → cmd → ack：app-01（作品04 の代役）→ 作品03 → 作品02（mcu-cpp-01）。

- app-01 が mcu-cpp-01 宛ての set_actuator（manual、fan_main 300、lease_s 9）を request で出す。作品03 は
  cmd（priority manual、同じ op・args・lease_s、origin は request）を出し、作品02 が実行して cmd/ack（done、applied）、
  作品03 は request/ack を accepted → done で返す。request/ack の cmd_id は cmd の cmd_id（第3章 request・cmd、第4章）
- 出力の値は telemetry の actuators（level・owner）で確かめる。owner は 03 の指令のリース中ならその priority（第3章、v0.2.1）。
  state の actuators は min・max・max_on_s だけで、出力の値は載らない（第3章 state。P3 決定事項2）
- 同じ request_id で送り直すと、作品03 は重複として現在の状態を返す（第4章：request_id を1時間記憶）。指令は1回だけ
- request のリースは期限で切れる：作品02 は受信時刻＋lease_s ちょうどで下位（ここでは既定値）に戻る（第4章 リース）。
  要求元が新しい request_id で送り直して更新する形（v0.2.7 #59）は S6 で確かめる
- max_on_s を超える lease_s の pump の指令は、ack に limited: true と applied（第4章 リース「安全制約が常に優先」、
  契約テスト limited_applied）。すぐ release する
- 本物の作品04（P5）：代役の確認のあとで作品04 を起動し、作品04 の API（POST /api/v1/requests）から同じ fan_main 300（lease_s 9）を出す。
  線の上の流れは代役と同じで、作品04 の要求は done、cmd_id は線の上と同じ、/actuators で fan_main が 300・manual
  （作品04 詳細設計 第6章・第8章）。同じ request_id の送り直しと pump の limited は代役のまま（作品04 には同じ request_id を
  送り直す操作の手段がない。作品04 での limited の表示は S6 で確かめる）
- request/ack の done には cmd/ack（done）の limited・applied がそのまま付く（第3章、v0.2.9 #67）
"""

from __future__ import annotations

from typing import Any

from tests.conftest import Running
from tests.support.app01 import resend_request, send_request
from tests.support.app04 import poll
from tests.support.checks import (
    APP,
    GATEWAY,
    MQTT_DEVICE,
    acl_denials,
    actuator_levels,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    cmd_acks,
    cmds_to,
    live,
    request_acks,
    wait_final_request_ack,
    wait_online,
    wait_record,
    wait_until_mono,
)
from tests.support.observer import Record

LEASE_S = 9
TELEMETRY_PERIOD_S = 1.0  # 作品02 の telemetry は lux の周期 1000ms で actuators を載せる（profiles/mcu-cpp-01.yaml）
MARGIN_S = 1.0
REQUEST_TIMEOUT_S = 10.0


def manual(target_id: str, level: int, lease_s: int = LEASE_S) -> dict[str, Any]:
    return {
        "kind": "manual",
        "target": MQTT_DEVICE,
        "op": "set_actuator",
        "args": {"id": target_id, "level": level},
        "lease_s": lease_s,
    }


def only_cmd_for(records: list[Record], request_id: str) -> list[Record]:
    return [
        c
        for c in cmds_to(records, MQTT_DEVICE)
        if (c.payload.get("origin") or {}).get("ref") == request_id
    ]


def test_request_becomes_cmd_and_ack(running: Running, broker: Any) -> None:
    wait_online(running, MQTT_DEVICE)
    request_id = send_request(broker, manual("fan_main", 300))
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert [a.payload["status"] for a in acks] == ["accepted", "done"], [a.to_json() for a in acks]
    cmd_id = acks[0].payload["cmd_id"]
    assert cmd_id and acks[-1].payload["cmd_id"] == cmd_id, [a.to_json() for a in acks]
    # cmd：作品03 が作り、priority manual、request と同じ op・args・lease_s、origin は request（第3・4章）
    cmds = only_cmd_for(running.observer.records, request_id)
    assert len(cmds) == 1, [c.to_json() for c in cmds]
    cmd = cmds[0].payload
    assert cmd["cmd_id"] == cmd_id and cmd["op"] == "set_actuator", cmd
    assert cmd["args"] == {"id": "fan_main", "level": 300} and cmd["lease_s"] == LEASE_S, cmd
    assert cmd["priority"] == "manual" and cmd["origin"] == {
        "kind": "request",
        "ref": request_id,
    }, cmd
    # cmd/ack：done、applied は実際の値、limited false（第3章 cmd/ack）
    ack = wait_record(running, lambda rs: cmd_acks(rs, MQTT_DEVICE, cmd_id), 5, "cmd/ack")
    assert ack.payload["status"] == "done" and ack.payload["applied"] == {"level": 300}, (
        ack.to_json()
    )
    assert ack.payload["limited"] is False, ack.to_json()
    assert cmds[0].index < ack.index < acks[-1].index
    # request/ack の done：cmd/ack の limited・applied をそのまま写す（v0.2.9 #67）
    assert acks[-1].payload["limited"] is False, acks[-1].to_json()
    assert acks[-1].payload["applied"] == {"level": 300}, acks[-1].to_json()
    # telemetry：fan_main は 300、owner manual（第3章 telemetry の owner）
    level = wait_record(
        running,
        lambda rs: [
            r
            for r, lv, owner in actuator_levels(
                after(rs, ack.received_mono), MQTT_DEVICE, "fan_main"
            )
            if lv == 300 and owner == "manual"
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "telemetry の fan_main が 300・manual",
    )
    running.report["request_to_done_s"] = round(acks[-1].received_mono - acks[0].received_mono, 3)
    running.report["ack_to_telemetry_s"] = round(level.received_mono - ack.received_mono, 3)
    running.report["first_request"] = {
        "request_id": request_id,
        "cmd_id": cmd_id,
        "ack_mono": ack.received_mono,
    }


def test_same_request_id_is_executed_once(running: Running, broker: Any) -> None:
    """同じ request_id の送り直し：作品03 は重複として現在の状態（done・同じ cmd_id）を返し、指令は出し直さない（第4章）。"""
    first = running.report["first_request"]
    request_id = first["request_id"]
    before = len(request_acks(running.observer.records, request_id))
    resend_request(broker, request_id)
    again = wait_record(
        running,
        lambda rs: request_acks(rs, request_id)[before:],
        REQUEST_TIMEOUT_S,
        "送り直した request の ack",
    )
    assert again.payload == {
        "request_id": request_id,
        "status": "done",
        "cmd_id": first["cmd_id"],
        "reason": None,
        "limited": False,
        "applied": {"level": 300},
    }, again.to_json()
    wait_until_mono(running, again.received_mono + MARGIN_S, "送り直しのあとの観測")
    assert len(only_cmd_for(running.observer.records, request_id)) == 1, (
        "同じ request_id で指令が2つ出た"
    )
    running.report["resend_ack"] = again.payload


def test_request_lease_expires_at_receive_plus_lease(running: Running) -> None:
    """request のリース（9秒）は更新されず、作品02 が受けてから9秒で既定値（level 0、owner none）に戻る（第4章 リース）。
    受けた時刻は cmd/ack の時刻で近似する（作品02 は受けた周期の中で出力と ack を終える：作品02 詳細設計 3.1）。"""
    ack_mono = running.report["first_request"]["ack_mono"]
    back = wait_record(
        running,
        lambda rs: [
            r
            for r, lv, owner in actuator_levels(after(rs, ack_mono), MQTT_DEVICE, "fan_main")
            if owner != "manual"
        ],
        LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S + 5,
        "リースの期限で fan_main が manual でなくなる",
    )
    levels = actuator_levels(after(running.observer.records, ack_mono), MQTT_DEVICE, "fan_main")
    last_manual = max(r.received_mono for r, _, owner in levels if owner == "manual")
    after_s = back.received_mono - ack_mono
    # 期限の前は manual のまま、期限のあと最初の telemetry で戻る（telemetry の周期の分だけ遅れて見える）
    assert last_manual - ack_mono <= LEASE_S + 0.2, last_manual - ack_mono
    assert LEASE_S - 0.2 <= after_s <= LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S, after_s
    level = next(lv for r, lv, _ in levels if r is back)
    owner = next(o for r, _, o in levels if r is back)
    assert level == 0 and owner == "none", (
        level,
        owner,
    )  # 下位（手動・ローカルルール）がないので既定値
    running.report["lease_expired_after_ack_s"] = round(after_s, 2)


def test_pump_lease_over_max_on_s_is_limited(running: Running, broker: Any) -> None:
    """max_on_s（30秒）を超える lease_s（60秒）の pump の指令は、ack に limited: true と applied（第4章 リース、
    profiles/mcu-cpp-01.yaml の pump max_on_s 30、契約テスト limited_applied）。すぐ release する。"""
    request_id = send_request(broker, manual("pump", 1000, lease_s=60))
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert acks[-1].payload["status"] == "done", [a.to_json() for a in acks]
    ack = wait_record(
        running,
        lambda rs: cmd_acks(rs, MQTT_DEVICE, acks[-1].payload["cmd_id"]),
        5,
        "pump の cmd/ack",
    )
    assert ack.payload["limited"] is True and "level" in (ack.payload.get("applied") or {}), (
        ack.to_json()
    )
    assert acks[-1].payload["limited"] is True, acks[-1].to_json()
    assert acks[-1].payload["applied"] == ack.payload["applied"], acks[-1].to_json()
    release = send_request(
        broker, {"kind": "manual", "target": MQTT_DEVICE, "op": "release", "args": {"id": "pump"}}
    )
    released = wait_final_request_ack(running, release, REQUEST_TIMEOUT_S)
    assert released[-1].payload["status"] == "done", [a.to_json() for a in released]
    off = wait_record(
        running,
        lambda rs: [
            r
            for r, lv, owner in actuator_levels(
                after(rs, released[-1].received_mono), MQTT_DEVICE, "pump"
            )
            if lv == 0 and owner != "manual"
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "release のあと pump が 0",
    )
    running.report["pump_limited_ack"] = ack.payload
    running.report["pump_release_to_off_s"] = round(
        off.received_mono - released[-1].received_mono, 2
    )


def app_requests(records: list[Record], request_id: str) -> list[Record]:
    """app-01 が発行した request（第2章：トピックは発信元）。"""
    return [
        r
        for r in live(records)
        if r.is_kind(APP, "request") and r.payload.get("request_id") == request_id
    ]


def test_app04_request_becomes_cmd_and_ack(running: Running) -> None:
    """作品04 の API から出した request も、代役と同じく cmd → cmd/ack → request/ack accepted → done になる（第3・4章）。
    作品04 の GET /requests/{id} は done で、cmd_id は線の上と同じ。/actuators で fan_main が 300・manual（作品04 詳細設計 第6章）。
    リースは更新されず、受けてから9秒で 0・none に戻る（第4章 リース）。"""
    app04 = running.app04
    app04.start()
    wait_online(running, APP)
    wait_online(running, MQTT_DEVICE)
    request_id = app04.request(
        MQTT_DEVICE, "set_actuator", {"id": "fan_main", "level": 300}, LEASE_S
    )
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert [a.payload["status"] for a in acks] == ["accepted", "done"], [a.to_json() for a in acks]
    sent = app_requests(running.observer.records, request_id)
    assert len(sent) == 1, [r.to_json() for r in sent]
    assert sent[0].payload == {
        "request_id": request_id,
        "kind": "manual",
        "target": MQTT_DEVICE,
        "op": "set_actuator",
        "args": {"id": "fan_main", "level": 300},
        "lease_s": LEASE_S,
    }, sent[0].to_json()
    cmd_id = acks[-1].payload["cmd_id"]
    cmds = only_cmd_for(running.observer.records, request_id)
    assert len(cmds) == 1 and cmds[0].payload["cmd_id"] == cmd_id, [c.to_json() for c in cmds]
    assert cmds[0].payload["priority"] == "manual" and cmds[0].payload["lease_s"] == LEASE_S
    ack = wait_record(running, lambda rs: cmd_acks(rs, MQTT_DEVICE, cmd_id), 5, "cmd/ack")
    assert ack.payload["status"] == "done" and ack.payload["applied"] == {"level": 300}
    # 作品04 の記録：done、cmd_id は線の上と同じ
    record = app04.wait_request(request_id, REQUEST_TIMEOUT_S)
    assert (record["status"], record["cmd_id"], record["origin"], record["kind"]) == (
        "done",
        cmd_id,
        "manual",
        "manual",
    ), record
    # /actuators：fan_main が 300・manual（作品04 は telemetry の actuators から作る）
    actuator = poll(
        lambda: (
            a
            if (a := app04.actuators()[(MQTT_DEVICE, "fan_main")])["level"] == 300
            and a["owner"] == "manual"
            else None
        ),
        TELEMETRY_PERIOD_S + MARGIN_S + 2,
        "作品04 の /actuators で fan_main が 300・manual",
    )
    # 作品04 は単発の要求を更新しない：受けてから lease_s で 0・none に戻る
    back = wait_record(
        running,
        lambda rs: [
            r
            for r, lv, owner in actuator_levels(
                after(rs, ack.received_mono), MQTT_DEVICE, "fan_main"
            )
            if owner != "manual"
        ],
        LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S + 5,
        "リースの期限で fan_main が manual でなくなる",
    )
    after_s = back.received_mono - ack.received_mono
    assert LEASE_S - 0.2 <= after_s <= LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S, after_s
    assert len(app_requests(running.observer.records, request_id)) == 1  # 送り直さない
    running.report["app04_request"] = {
        "request_to_done_s": round(acks[-1].received_mono - sent[0].received_mono, 3),
        "app04_record": {k: record[k] for k in ("status", "cmd_id", "attempts")},
        "actuator": {k: actuator[k] for k in ("level", "owner")},
        "lease_expired_after_ack_s": round(after_s, 2),
    }


def test_common_checks(running: Running) -> None:
    """全メッセージが Schema に適合し、重複がなく、ACL の拒否がない（第1〜5章・第8章）。cmd・request/ack の発信元は gw-01。"""
    assert_schema_and_topics(running.observer.records)
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    assert not {
        k: v for k, v in gaps.items() if k.startswith((MQTT_DEVICE + "/", GATEWAY + "/"))
    }, gaps
    assert not acl_denials(running.system.mosquitto_log())
