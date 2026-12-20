"""S6 リースと調停（led_grow・fan_main・pump の土壌水分センサー故障）。

作品03 のルール iotsi-led-on-humid（config/gw-01/rules.yaml：humidity ≥ 80 が2秒 → led_grow 700、hold、lease 9秒）を、
作品02 の起動時の引数で成り立たせ、途中で外す（P3 決定事項1・4）。時刻は作品02 の起動からの秒。
- 更新：作品03 は lease_s の3分の1（3秒）ごとに新しい cmd_id で送り直し、その間 led_grow は 700・owner auto（第4章 リース）
- 低い優先度（schedule）の request は、auto の制御を上書きしない：rejected（lower_priority）（第3章 request/ack の reason、
  第4章 優先度：auto ＞ schedule）
- 高い優先度（manual、lease 4秒）の request は上書きする。manual の期限のあと、作品03 はルールの指令を引き継いで送り直す
  （作品03 open-questions #24：上位に奪われた所有者が引き継ぐ）
- 条件が外れたら、作品03 は RULE_CLEARED と release を出し（作品03 基本設計 第6章「hold の指令は…解除時に release」）、
  作品02 は下位（ここでは既定値）に戻る
- interlock（デバイス）はすべてに勝つ：temp_air 46℃ の間の fan_main 300（manual）は ack が limited: true・applied 1000、
  owner interlock（第4章 優先度・リース、作品02 #20・#21）
- 土壌水分センサーの故障中の pump の指令は rejected（unsafe）（作品02 #23）。request/ack は failed（デバイスの reason。
  作品03 open-questions #22）
- request から作ったリースは要求元が更新する（第4章 リース、v0.2.7 #59）：app-01 が lease_s/3（3秒）ごとに新しい request_id で
  送り直すと、作品03 はそれぞれを新しい cmd_id の cmd にし、led_grow は最初のリースの期限を越えて 400・manual のまま。
  送り直しをやめると、作品03 は更新せず、最後の指令の受信から lease_s で既定値（0・none）に戻る
- 丸められたことは request/ack の done の limited・applied で要求元に伝わる（第3章、v0.2.9 #67）。2回目の高温の間に本物の作品04 から
  fan_main 300 を要求し、作品04 の API が limited・applied を返し、画面が「安全制約により 100% で実行しました」と出すことを確かめる
- 本物の作品04 の保持（P5）：代役の確認のあと、POST /api/v1/holds で led_grow 400 を保持する。作品04 は lease_s 60 の
  request を、開始から20秒ごとに新しい request_id で送り直し（v0.2.7 #59、作品04 詳細設計 第6章「保持」）、作品03 はそれぞれを
  新しい cmd_id の cmd にする。最初のリースの期限（60秒）を越えても 400・manual のまま。DELETE /holds/{id} で release が出て 0・none に戻る。
  ルールの hold・schedule の優先度・lease 9秒の送り直しは代役のまま（作品04 は lease_s 60 の保持と、優先度 manual の操作しか出さない）
"""

from __future__ import annotations

import itertools
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.conftest import Running
from tests.support.app01 import send_request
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
    events,
    live,
    wait_final_request_ack,
    wait_online,
    wait_record,
    wait_until_mono,
)
from tests.support.observer import Record

RULE = "iotsi-led-on-humid"
LEASE_S = 9  # config/gw-01/rules.yaml
RENEW_S = LEASE_S / 3  # 第4章：lease_s の3分の1ごと
TELEMETRY_PERIOD_S = 1.0
MARGIN_S = 1.0
REQUEST_TIMEOUT_S = 10.0
# 作品02 の起動からの秒（刺激）
HUMID_ON, HUMID_OFF = 3, 30
HOT_ON, HOT_OFF = 3, 12
HOT2_ON, HOT2_OFF = 58, 85  # 作品04 の要求が安全制約で丸められる確認（代役の送り直しのあと）
SOIL_FAULT = (18, 45)
MCU_CPP_01_ARGS = [
    "--sim",
    f"humidity=85@{HUMID_ON}",
    "--sim",
    f"humidity=50@{HUMID_OFF}",
    "--sim",
    f"temp_air=46@{HOT_ON}",
    "--sim",
    f"temp_air=25@{HOT_OFF}",
    "--sim",
    f"temp_air=46@{HOT2_ON}",
    "--sim",
    f"temp_air=25@{HOT2_OFF}",
    "--sim-fault",
    f"soil_moisture@{SOIL_FAULT[0]}-{SOIL_FAULT[1]}",
]
# テストの操作（作品02 の起動からの秒）
FAN_REQUEST_AT = 8  # 高温インターロックの間
SCHEDULE_AT = 14  # ルールの保持の間
MANUAL_AT = 17
MANUAL_LEASE_S = 4
RENEW_REQUESTS = 4  # 0・3・6・9秒に送る：最初のリースの期限（9秒）を越えて保つ
RENEW_LEVEL = 400
PUMP_AT = 31  # 土壌水分センサーの故障の間（soil の周期 10秒で fault が載ったあと）
# 作品04 の保持（作品04 詳細設計 第6章「保持」）
HOLD_LEASE_S = 60
HOLD_RENEW_S = 20
HOLD_LEVEL = 400
HOLD_UNTIL = timedelta(minutes=10)
HOLD_RENEW_TOLERANCE_S = 1.0
INTERLOCK_TIMEOUT_S = 5.0


def start_mono(running: Running) -> float:
    """作品02 が起動した時刻（monotonic）の近似：最初の online の state を受けた時刻（起動から数十 ms）。"""
    found = [
        r
        for r in running.observer.records
        if r.topic_device == MQTT_DEVICE
        and r.topic_kind == "state"
        and not r.retain
        and r.payload.get("status") == "online"
    ]
    assert found, "mcu-cpp-01 の online の state がない"
    return found[0].received_mono


def at(running: Running, seconds: float) -> float:
    t = start_mono(running) + seconds
    wait_until_mono(running, t, f"作品02 の起動から {seconds} 秒")
    return t


def rule_cmds(records: list[Record]) -> list[Record]:
    return [
        c
        for c in cmds_to(records, MQTT_DEVICE, "led_grow")
        if (c.payload.get("origin") or {}).get("ref") == RULE
    ]


def request(
    level: int, target: str = "led_grow", kind: str = "manual", lease_s: int = LEASE_S
) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "kind": kind,
        "target": MQTT_DEVICE,
        "op": "set_actuator",
        "args": {"id": target, "level": level},
        "lease_s": lease_s,
    }
    if kind == "schedule":
        spec["schedule_id"] = 1
    return spec


def test_interlock_beats_manual_request(running: Running, broker: Any) -> None:
    wait_online(running, MQTT_DEVICE)
    at(running, FAN_REQUEST_AT)
    active = [
        e
        for e in events(running.observer.records, MQTT_DEVICE, "INTERLOCK_ACTIVE")
        if e.payload.get("detail") == {"id": "fan_main", "rule": "temp_high"}
    ]
    assert active, "高温のインターロックが効いていない（INTERLOCK_ACTIVE がない）"
    request_id = send_request(broker, request(300, target="fan_main"))
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert acks[-1].payload["status"] == "done", [a.to_json() for a in acks]
    ack = wait_record(
        running,
        lambda rs: cmd_acks(rs, MQTT_DEVICE, acks[-1].payload["cmd_id"]),
        5,
        "fan の cmd/ack",
    )
    assert ack.payload["limited"] is True and ack.payload["applied"] == {"level": 1000}, (
        ack.to_json()
    )
    # request/ack の done にも、そのまま写る（第3章 request/ack、v0.2.9 #67）
    assert acks[-1].payload["limited"] is True, acks[-1].to_json()
    assert acks[-1].payload["applied"] == {"level": 1000}, acks[-1].to_json()
    fan = wait_record(
        running,
        lambda rs: [
            r for r, lv, o in actuator_levels(after(rs, ack.received_mono), MQTT_DEVICE, "fan_main")
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "fan_main の telemetry",
    )
    level = next((lv, o) for r, lv, o in actuator_levels([fan], MQTT_DEVICE, "fan_main"))
    assert level == (1000, "interlock"), level
    running.report["fan_limited_ack"] = ack.payload


def test_rule_hold_renews_every_third_of_lease(running: Running) -> None:
    at(running, SCHEDULE_AT - 0.5)
    fired = [
        e
        for e in events(running.observer.records, GATEWAY, "RULE_FIRED")
        if e.payload["detail"]["rule_id"] == RULE
    ]
    assert len(fired) == 1, [e.to_json() for e in fired]
    cmds = rule_cmds(running.observer.records)
    assert len(cmds) >= 3, [c.to_json() for c in cmds]
    assert len({c.payload["cmd_id"] for c in cmds}) == len(cmds), "更新の cmd_id が同じ"
    assert all(
        c.payload["op"] == "set_actuator"
        and c.payload["args"] == {"id": "led_grow", "level": 700}
        and c.payload["priority"] == "auto"
        and c.payload["lease_s"] == LEASE_S
        for c in cmds
    ), cmds
    intervals = [round(b.received_mono - a.received_mono, 2) for a, b in itertools.pairwise(cmds)]
    assert all(abs(i - RENEW_S) <= 0.3 for i in intervals), intervals
    for c in cmds:
        ack = cmd_acks(running.observer.records, MQTT_DEVICE, c.payload["cmd_id"])
        assert (
            ack
            and ack[0].payload["status"] == "done"
            and ack[0].payload["applied"] == {"level": 700}
        ), ack
    # 更新が続く間は 700・auto のまま
    held = actuator_levels(
        after(running.observer.records, cmds[0].received_mono + TELEMETRY_PERIOD_S + 0.1),
        MQTT_DEVICE,
        "led_grow",
    )
    assert held and all((lv, o) == (700, "auto") for _, lv, o in held), [
        (lv, o) for _, lv, o in held
    ]
    running.report["renew_intervals_s"] = intervals


def test_lower_priority_request_does_not_override(running: Running, broker: Any) -> None:
    at(running, SCHEDULE_AT)
    request_id = send_request(broker, request(100, kind="schedule"))
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert [a.payload["status"] for a in acks] == ["rejected"], [a.to_json() for a in acks]
    assert acks[0].payload["reason"] == "lower_priority", acks[0].to_json()
    assert not [
        c
        for c in cmds_to(running.observer.records, MQTT_DEVICE)
        if (c.payload.get("origin") or {}).get("ref") == request_id
    ]
    running.report["schedule_ack"] = acks[0].payload


def test_higher_priority_request_overrides_then_rule_takes_over(
    running: Running, broker: Any
) -> None:
    at(running, MANUAL_AT)
    request_id = send_request(broker, request(200, lease_s=MANUAL_LEASE_S))
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert acks[-1].payload["status"] == "done", [a.to_json() for a in acks]
    ack = wait_record(
        running,
        lambda rs: cmd_acks(rs, MQTT_DEVICE, acks[-1].payload["cmd_id"]),
        5,
        "manual の cmd/ack",
    )
    wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(after(rs, ack.received_mono), MQTT_DEVICE, "led_grow")
            if (lv, o) == (200, "manual")
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "led_grow が 200・manual",
    )
    # manual の間はルールの指令を出さない（作品03 の調停：auto ＜ manual）
    takeover = wait_record(
        running,
        lambda rs: rule_cmds(after(rs, ack.received_mono)),
        MANUAL_LEASE_S + MARGIN_S,
        "ルールの指令の引き継ぎ",
    )
    takeover_after = takeover.received_mono - ack.received_mono
    assert MANUAL_LEASE_S - 0.3 <= takeover_after <= MANUAL_LEASE_S + MARGIN_S, takeover_after
    wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(
                after(rs, takeover.received_mono), MQTT_DEVICE, "led_grow"
            )
            if (lv, o) == (700, "auto")
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "led_grow が 700・auto に戻る",
    )
    running.report["takeover"] = {
        "after_manual_ack_s": round(takeover_after, 2),
        "lease_s": takeover.payload["lease_s"],
    }


def test_pump_rejected_while_soil_sensor_faulty(running: Running, broker: Any) -> None:
    at(running, PUMP_AT)
    request_id = send_request(broker, request(1000, target="pump"))
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    cmd_id = acks[0].payload.get("cmd_id")
    ack = wait_record(running, lambda rs: cmd_acks(rs, MQTT_DEVICE, cmd_id), 5, "pump の cmd/ack")
    assert ack.payload["status"] == "rejected" and ack.payload["reason"] == "unsafe", ack.to_json()
    assert acks[-1].payload["status"] == "failed" and acks[-1].payload["reason"] == "unsafe", [
        a.to_json() for a in acks
    ]
    running.report["pump_unsafe"] = {"cmd_ack": ack.payload, "request_ack": acks[-1].payload}


def test_rule_clear_sends_release(running: Running) -> None:
    off = at(running, HUMID_OFF)
    cleared = wait_record(
        running,
        lambda rs: [
            e
            for e in events(after(rs, off - 1), GATEWAY, "RULE_CLEARED")
            if e.payload["detail"]["rule_id"] == RULE
        ],
        5,
        "RULE_CLEARED",
    )
    release = wait_record(
        running,
        lambda rs: (
            [
                c
                for c in rule_cmds(after(rs, cleared.received_mono - 0.1))
                if c.payload["op"] == "release"
            ]
            or [
                c
                for c in cmds_to(after(rs, cleared.received_mono - 0.1), MQTT_DEVICE, "led_grow")
                if c.payload["op"] == "release"
            ]
        ),
        3,
        "release の cmd",
    )
    assert (
        release.payload["args"] == {"id": "led_grow"} and release.payload["priority"] == "auto"
    ), release.to_json()
    ack = wait_record(
        running,
        lambda rs: cmd_acks(rs, MQTT_DEVICE, release.payload["cmd_id"]),
        5,
        "release の ack",
    )
    assert ack.payload["status"] == "done", ack.to_json()
    wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(after(rs, ack.received_mono), MQTT_DEVICE, "led_grow")
            if (lv, o) == (0, "none")
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "release のあと led_grow が既定値",
    )
    later = [c for c in rule_cmds(after(running.observer.records, release.received_mono + 0.01))]
    assert not later, [c.to_json() for c in later]  # 解除のあとは送り直さない
    running.report["release"] = {"after_humidity_off_s": round(release.received_mono - off, 2)}


def test_requester_renews_request_lease(running: Running, broker: Any) -> None:
    """app-01 が新しい request_id で lease_s/3 ごとに送り直して値を保ち、やめると期限で戻る（第4章 リース、#59）。
    ルールを外したあと（led_grow は 0・none）に行う。"""
    sent: list[tuple[str, float]] = []
    base = time.monotonic()
    for i in range(RENEW_REQUESTS):
        wait_until_mono(running, base + i * RENEW_S, f"{i + 1} 回目の送り直し")
        sent.append(
            (
                send_request(
                    broker,
                    {
                        "kind": "manual",
                        "target": MQTT_DEVICE,
                        "op": "set_actuator",
                        "args": {"id": "led_grow", "level": RENEW_LEVEL},
                        "lease_s": LEASE_S,
                    },
                ),
                time.monotonic(),
            )
        )
    results = []
    for request_id, _ in sent:
        acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
        assert [a.payload["status"] for a in acks] == ["accepted", "done"], [
            a.to_json() for a in acks
        ]
        cmds = [
            c
            for c in cmds_to(running.observer.records, MQTT_DEVICE, "led_grow")
            if (c.payload.get("origin") or {}).get("ref") == request_id
        ]
        assert len(cmds) == 1 and cmds[0].payload["cmd_id"] == acks[-1].payload["cmd_id"], [
            c.to_json() for c in cmds
        ]
        assert cmds[0].payload["lease_s"] == LEASE_S and cmds[0].payload["priority"] == "manual", (
            cmds[0].to_json()
        )
        ack = wait_record(
            running,
            lambda rs, c=cmds[0]: cmd_acks(rs, MQTT_DEVICE, c.payload["cmd_id"]),
            5,
            "cmd/ack",
        )
        assert ack.payload["status"] == "done" and ack.payload["applied"] == {
            "level": RENEW_LEVEL
        }, ack.to_json()
        results.append((request_id, cmds[0], ack))
    assert (
        len({r for r, _, _ in results})
        == len({c.payload["cmd_id"] for _, c, _ in results})
        == RENEW_REQUESTS
    )
    first_ack, last_cmd, last_ack = results[0][2], results[-1][1], results[-1][2]
    # 送り直している間は、最初のリースの期限（first_ack＋9秒）を越えても 400・manual のまま
    back = wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(
                after(rs, last_ack.received_mono), MQTT_DEVICE, "led_grow"
            )
            if o != "manual"
        ],
        LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S + 5,
        "送り直しをやめたあと期限で戻る",
    )
    held = [
        (lv, o)
        for r, lv, o in actuator_levels(running.observer.records, MQTT_DEVICE, "led_grow")
        if first_ack.received_mono + TELEMETRY_PERIOD_S + 0.1
        <= r.received_mono
        < last_ack.received_mono + LEASE_S - 0.2
    ]
    assert held and set(held) == {(RENEW_LEVEL, "manual")}, sorted(set(held))
    assert (
        last_ack.received_mono - first_ack.received_mono >= (RENEW_REQUESTS - 1) * RENEW_S - 0.5
    )  # 期限を越えて保った
    # やめたら：作品03 は更新せず（led_grow の cmd は出ない）、最後の指令の受信から lease_s で既定値に戻る
    expired_after = back.received_mono - last_ack.received_mono
    assert LEASE_S - 0.2 <= expired_after <= LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S, expired_after
    level, owner = next((lv, o) for r, lv, o in actuator_levels([back], MQTT_DEVICE, "led_grow"))
    assert (level, owner) == (0, "none"), (level, owner)
    later = cmds_to(
        after(running.observer.records, last_cmd.received_mono + 0.01), MQTT_DEVICE, "led_grow"
    )
    assert not [c for c in later if c.received_mono <= back.received_mono], [
        c.to_json() for c in later
    ]
    running.report["requester_renewal"] = {
        "requests": RENEW_REQUESTS,
        "send_intervals_s": [round(b[1] - a[1], 2) for a, b in itertools.pairwise(sent)],
        "held_until_after_first_ack_s": round(back.received_mono - first_ack.received_mono, 2),
        "expired_after_last_ack_s": round(expired_after, 2),
    }


def app_requests(records: list[Record], actuator: str) -> list[Record]:
    """app-01 が発行した、actuator への request（第2章：トピックは発信元）。"""
    return [
        r
        for r in live(records)
        if r.is_kind(APP, "request") and (r.payload.get("args") or {}).get("id") == actuator
    ]


def test_app04_shows_limited_result(running: Running) -> None:
    """高温インターロックの間に、作品04 の API から fan_main 300 を要求する。作品02 は 1000 に丸めて done・limited true、
    作品03 は limited・applied を request/ack の done に写す（第3・4章、v0.2.9 #67）。作品04 はその値を記録して API で返し、
    画面に「安全制約により 100% で実行しました」と出す（作品04 詳細設計 第6章・第8章。丸められても done で、失敗ではない）。"""
    app04 = running.app04
    app04.start()
    wait_online(running, APP)
    hot = at(running, HOT2_ON)
    wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(after(rs, hot), MQTT_DEVICE, "fan_main")
            if (lv, o) == (1000, "interlock")
        ],
        INTERLOCK_TIMEOUT_S,
        "2回目の高温で fan_main が 1000・interlock",
    )
    request_id = app04.request(
        MQTT_DEVICE, "set_actuator", {"id": "fan_main", "level": 300}, LEASE_S
    )
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert [a.payload["status"] for a in acks] == ["accepted", "done"], [a.to_json() for a in acks]
    done = acks[-1].payload
    assert done["limited"] is True and done["applied"] == {"level": 1000}, acks[-1].to_json()
    ack = cmd_acks(running.observer.records, MQTT_DEVICE, done["cmd_id"])
    assert ack and ack[0].payload["limited"] is True, [a.to_json() for a in ack]
    assert ack[0].payload["applied"] == {"level": 1000}, ack[0].to_json()

    record = app04.wait_request(request_id, REQUEST_TIMEOUT_S)
    assert (record["status"], record["limited"], record["applied"]) == (
        "done",
        True,
        {"level": 1000},
    ), record
    page = app04.page(f"/partials/requests/{request_id}")
    assert "安全制約により 100% で実行しました" in page, page
    running.report["app04_limited"] = {
        "request_ack": done,
        "record": {k: record[k] for k in ("status", "limited", "applied")},
    }


def test_app04_hold_renews_with_new_request_ids(running: Running) -> None:
    """作品04 の保持：lease_s 60 の request を20秒ごとに新しい request_id で送り直し、作品03 はそれぞれを新しい cmd_id の
    cmd（manual、lease 60）にする。最初のリースの期限を越えても led_grow は 400・manual。解除で release → 0・none
    （第4章 リース、v0.2.7 #59、作品04 詳細設計 第6章「保持」）。ルールを外し、代役の送り直しが期限で戻ったあとに行う
    （作品04 は前のテストで起動した）。"""
    app04 = running.app04
    begin = time.monotonic()
    started = app04.start_hold(MQTT_DEVICE, "led_grow", HOLD_LEVEL, datetime.now(UTC) + HOLD_UNTIL)
    hold_id = int(started["id"])
    assert started["status"] == "active" and started["lease_s"] == HOLD_LEASE_S, started

    first_ack = wait_record(
        running,
        lambda rs: [
            a
            for r in app_requests(after(rs, begin), "led_grow")[:1]
            for c in cmds_to(rs, MQTT_DEVICE, "led_grow")
            if (c.payload.get("origin") or {}).get("ref") == r.payload["request_id"]
            for a in cmd_acks(rs, MQTT_DEVICE, c.payload["cmd_id"])
        ],
        REQUEST_TIMEOUT_S,
        "保持の最初の cmd/ack",
    )
    # 最初のリースの期限（cmd/ack＋60秒）を越えるまで観測する
    wait_until_mono(
        running,
        first_ack.received_mono + HOLD_LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S,
        "最初のリースの期限を越える",
    )
    sent = app_requests(after(running.observer.records, begin), "led_grow")
    assert len(sent) >= HOLD_LEASE_S // HOLD_RENEW_S + 1, [r.to_json() for r in sent]
    assert sent[0].payload["request_id"] == started["request_id"], sent[0].to_json()
    assert len({r.payload["request_id"] for r in sent}) == len(sent), "送り直しの request_id が同じ"
    assert all(
        r.payload["kind"] == "manual"
        and r.payload["op"] == "set_actuator"
        and r.payload["args"] == {"id": "led_grow", "level": HOLD_LEVEL}
        and r.payload["lease_s"] == HOLD_LEASE_S
        for r in sent
    ), [r.to_json() for r in sent]
    intervals = [round(b.received_mono - a.received_mono, 2) for a, b in itertools.pairwise(sent)]
    assert all(abs(i - HOLD_RENEW_S) <= HOLD_RENEW_TOLERANCE_S for i in intervals), intervals
    # 作品03 はそれぞれを新しい cmd_id の cmd（manual、lease 60）にし、作品02 は done
    cmd_ids = []
    for r in sent:
        acks = wait_final_request_ack(running, r.payload["request_id"], REQUEST_TIMEOUT_S)
        assert [a.payload["status"] for a in acks] == ["accepted", "done"], [
            a.to_json() for a in acks
        ]
        cmds = [
            c
            for c in cmds_to(running.observer.records, MQTT_DEVICE, "led_grow")
            if (c.payload.get("origin") or {}).get("ref") == r.payload["request_id"]
        ]
        assert len(cmds) == 1 and cmds[0].payload["cmd_id"] == acks[-1].payload["cmd_id"], [
            c.to_json() for c in cmds
        ]
        assert (
            cmds[0].payload["priority"] == "manual" and cmds[0].payload["lease_s"] == HOLD_LEASE_S
        )
        cmd_ids.append(cmds[0].payload["cmd_id"])
    assert len(set(cmd_ids)) == len(cmd_ids), cmd_ids
    held = [
        (lv, o)
        for r, lv, o in actuator_levels(running.observer.records, MQTT_DEVICE, "led_grow")
        if first_ack.received_mono + TELEMETRY_PERIOD_S + 0.1 <= r.received_mono
    ]
    assert held and set(held) == {(HOLD_LEVEL, "manual")}, sorted(set(held))
    hold = app04.hold(hold_id)
    assert hold["status"] == "active", hold
    actuator = app04.actuators()[(MQTT_DEVICE, "led_grow")]
    assert (actuator["level"], actuator["owner"], (actuator["hold"] or {}).get("id")) == (
        HOLD_LEVEL,
        "manual",
        hold_id,
    ), actuator

    # 解除：release の request（origin hold）→ cmd release → 0・none（作品04 詳細設計 第6章 保持の終了の表）
    release_id = app04.release_hold(hold_id)
    released = wait_final_request_ack(running, release_id, REQUEST_TIMEOUT_S)
    assert released[-1].payload["status"] == "done", [a.to_json() for a in released]
    release = [
        r
        for r in app_requests(running.observer.records, "led_grow")
        if r.payload["request_id"] == release_id
    ]
    assert release and release[0].payload["op"] == "release", [r.to_json() for r in release]
    off = wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(
                after(rs, released[-1].received_mono), MQTT_DEVICE, "led_grow"
            )
            if (lv, o) == (0, "none")
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "解除のあと led_grow が 0・none",
    )
    ended = poll(
        lambda: h if (h := app04.hold(hold_id))["status"] == "ended" else None,
        REQUEST_TIMEOUT_S,
        "作品04 の保持が ended",
    )
    assert ended["end_reason"] == "released", ended
    running.report["app04_hold"] = {
        "requests": len(sent),
        "renew_intervals_s": intervals,
        "held_after_first_ack_s": round(off.received_mono - first_ack.received_mono, 2),
        "release_to_off_s": round(off.received_mono - released[-1].received_mono, 2),
    }


def test_common_checks(running: Running) -> None:
    assert_schema_and_topics(running.observer.records)
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    assert not {
        k: v for k, v in gaps.items() if k.startswith((MQTT_DEVICE + "/", GATEWAY + "/"))
    }, gaps
    assert not acl_denials(running.system.mosquitto_log())
