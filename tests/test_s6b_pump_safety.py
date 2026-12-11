"""S6b 安全制約はリースより優先する：ポンプの連続運転 30秒（第4章 リース「デバイスの安全制約はリースより常に優先する」）。

作品03 のルール iotsi-pump-on-humid-aux（config/gw-01/rules.yaml：humidity_aux ≥ 80 が2秒 → pump 1000、hold、lease 9秒）を
作品02 の起動時の引数で成り立たせる。作品03 は3秒ごとにリースを更新し続けるが、作品02 は：
- 出力が30秒続いたら pump を 0 にし、INTERLOCK_ACTIVE（detail {"id":"pump","rule":"max_on_s"}）を1件出す。telemetry の owner は
  interlock（作品02 #17・#24、詳細設計 4.3）
- 止めたあとの更新（同じ 1000 の要求）では再開しない。解除は「要求がいったん0に戻り、かつ停止から60秒」（作品02 #17）で、
  更新は要求を 1000 のまま保つので解除の条件を満たさない
- その更新の ack は、出力を上限 0 に丸めて done・limited: true・applied {level 0}（作品02 #20、詳細設計 第8章
  「インターロックに反する指令：出力を丸め、ack に limited: true と applied」）
条件が外れたら、作品03 は release を出す（S6 と同じ）。
"""

from __future__ import annotations

from tests.conftest import Running
from tests.support.checks import (
    GATEWAY,
    MQTT_DEVICE,
    acl_denials,
    actuator_levels,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    cmd_acks,
    cmds_to,
    events,
    wait_online,
    wait_record,
    wait_until_mono,
)
from tests.support.observer import Record

RULE = "iotsi-pump-on-humid-aux"
LEASE_S = 9
MAX_ON_S = 30  # profiles/mcu-cpp-01.yaml の pump max_on_s、作品02 #17
TELEMETRY_PERIOD_S = 1.0
MARGIN_S = 1.0
HUMID_AUX_ON, HUMID_AUX_OFF = 3, 45
MCU_CPP_01_ARGS = [
    "--sim",
    f"humidity_aux=85@{HUMID_AUX_ON}",
    "--sim",
    f"humidity_aux=40@{HUMID_AUX_OFF}",
]
RULE_FIRE_TIMEOUT_S = 10.0


def pump_cmds(records: list[Record]) -> list[Record]:
    return [
        c
        for c in cmds_to(records, MQTT_DEVICE, "pump")
        if (c.payload.get("origin") or {}).get("ref") == RULE
    ]


def first_ack(running: Running, cmd: Record) -> Record:
    return wait_record(
        running, lambda rs: cmd_acks(rs, MQTT_DEVICE, cmd.payload["cmd_id"]), 5, "pump の cmd/ack"
    )


def test_safety_stops_pump_while_lease_is_renewed(running: Running) -> None:
    wait_online(running, MQTT_DEVICE)
    first = wait_record(running, pump_cmds, RULE_FIRE_TIMEOUT_S, "ポンプのルールの指令")
    ack = first_ack(running, first)
    assert ack.payload["status"] == "done" and ack.payload["limited"] is False, ack.to_json()
    assert ack.payload["applied"] == {"level": 1000}, ack.to_json()
    # 30秒の連続運転で止まる（INTERLOCK_ACTIVE）。それまでは 1000・auto
    active = wait_record(
        running,
        lambda rs: [
            e
            for e in events(after(rs, ack.received_mono), MQTT_DEVICE, "INTERLOCK_ACTIVE")
            if e.payload.get("detail") == {"id": "pump", "rule": "max_on_s"}
        ],
        MAX_ON_S + MARGIN_S + 2,
        "ポンプの INTERLOCK_ACTIVE",
    )
    stop_after = active.received_mono - ack.received_mono
    assert MAX_ON_S - 0.5 <= stop_after <= MAX_ON_S + MARGIN_S, stop_after
    running_levels = actuator_levels(
        [
            r
            for r in after(running.observer.records, ack.received_mono + TELEMETRY_PERIOD_S + 0.1)
            if r.received_mono < active.received_mono - 0.1
        ],
        MQTT_DEVICE,
        "pump",
    )
    assert running_levels and all((lv, o) == (1000, "auto") for _, lv, o in running_levels), (
        running_levels[-3:]
    )
    # 止めたあとも作品03 は更新を続ける（リースはまだ残っている）
    wait_until_mono(
        running, active.received_mono + 3 * (LEASE_S / 3) + 0.5, "止めたあとの更新を3回見る"
    )
    renewals = pump_cmds(after(running.observer.records, active.received_mono))
    assert len(renewals) >= 2, [c.to_json() for c in renewals]
    # 更新の ack は丸めて done・limited・applied 0。出力は 0・interlock のまま
    for c in renewals:
        a = first_ack(running, c)
        assert a.payload["status"] == "done" and a.payload["limited"] is True, a.to_json()
        assert a.payload["applied"] == {"level": 0}, a.to_json()
    stopped = actuator_levels(
        after(running.observer.records, active.received_mono + TELEMETRY_PERIOD_S + 0.1),
        MQTT_DEVICE,
        "pump",
    )
    assert stopped and all((lv, o) == (0, "interlock") for _, lv, o in stopped), stopped[-3:]
    running.report["pump"] = {
        "stop_after_first_ack_s": round(stop_after, 2),
        "renewals_after_stop": len(renewals),
        "renewal_ack": first_ack(running, renewals[0]).payload,
    }


def test_rule_clear_releases_pump(running: Running) -> None:
    cleared = wait_record(
        running,
        lambda rs: [
            e for e in events(rs, GATEWAY, "RULE_CLEARED") if e.payload["detail"]["rule_id"] == RULE
        ],
        HUMID_AUX_OFF + 10,
        "ポンプのルールの RULE_CLEARED",
    )
    release = wait_record(
        running,
        lambda rs: [
            c
            for c in pump_cmds(after(rs, cleared.received_mono - 0.1))
            if c.payload["op"] == "release"
        ],
        3,
        "pump の release",
    )
    ack = first_ack(running, release)
    assert ack.payload["status"] == "done", ack.to_json()
    later = [c for c in pump_cmds(after(running.observer.records, release.received_mono + 0.01))]
    assert not later, [c.to_json() for c in later]


def test_common_checks(running: Running) -> None:
    assert_schema_and_topics(running.observer.records)
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    assert not {
        k: v for k, v in gaps.items() if k.startswith((MQTT_DEVICE + "/", GATEWAY + "/"))
    }, gaps
    assert not acl_denials(running.system.mosquitto_log())
