"""S8 作品02（mcu-cpp-01）の再起動：SIGKILL のあと、(a) すぐ起動し直す、(b) LWT を見届けて数秒おいてから起動し直す。

刺激は作品02 の起動時の引数（P3 決定事項1）：humidity 85（起動のときから）で作品03 のルール iotsi-led-on-humid
（config/gw-01/rules.yaml：led_grow 700、hold、lease 9秒）を成り立たせ続ける。起動し直しても同じ引数なので条件は変わらない。
再起動の前に manual の request（fan_main 300、lease 60秒）を出しておく。

どちらも：
- SIGKILL で TCP が閉じるので、Mosquitto が LWT（offline の state、止める前の boot_id）を出す（第2章 state）
- 起動し直した作品02 は新しい boot_id で online の state → BOOT を1回（第6章 BOOT、v0.2.6 #58）。
  reset_reason は MCU_CPP_01_RESET_REASON（作品02 README）：(a) power_on、(b) watchdog。seq は新しい boot_id で数え直す（第3章 seq）
- 作品03 は DEVICE_OFFLINE → DEVICE_ONLINE
- 作品02 は起動時に全出力を 0 から始める（作品02 基本設計「起動直後は全アクチュエーター停止から始める」）。
  再起動の前の manual のリースは戻らない：fan_main は 0・none（request のリースの更新は要求元の仕事で、
  作品03 は更新しない。第4章 リース、v0.2.7 #59）
- ルールの保持（hold）は作品03 の更新（lease_s/3＝3秒ごと、新しい cmd_id。第4章 リース）で戻る：led_grow は 700・auto
  （上限は online から次の更新までの3秒＋telemetry の周期＋余裕）。作品02 が offline の間に作品03 が更新を送るかは記録だけする
"""

from __future__ import annotations

import time
from typing import Any

from tests.conftest import Running
from tests.support.app01 import send_request
from tests.support.checks import (
    MQTT_DEVICE,
    acl_denials,
    actuator_levels,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    boot_events,
    cmd_acks,
    cmds_to,
    gw_device_events,
    states,
    wait_final_request_ack,
    wait_online,
    wait_record,
    wait_until_mono,
)
from tests.support.observer import Record, by_kind
from tests.support.system import LOG_DIR

RULE = "iotsi-led-on-humid"
LEASE_S = 9
RENEW_S = LEASE_S / 3
TELEMETRY_PERIOD_S = 1.0
MARGIN_S = 1.5
LWT_TIMEOUT_S = 5.0  # SIGKILL で TCP が閉じるので Mosquitto はすぐ LWT を出す
RESTART_TO_BOOT_S = 15.0
DOWN_S = 5.0  # (b) の止めている時間（刺激そのものの長さ）
REQUEST_TIMEOUT_S = 10.0
MCU_CPP_01_ARGS = ["--sim", "humidity=85"]


def online_boot_id(running: Running) -> str:
    online = states(running.observer.records, MQTT_DEVICE, "online")
    assert online and online[-1].message
    return str(online[-1].message["boot_id"])


def led_700(rs: list[Record], since: float) -> list[Record]:
    return [
        r
        for r, lv, o in actuator_levels(after(rs, since), MQTT_DEVICE, "led_grow")
        if (lv, o) == (700, "auto")
    ]


def prepare(running: Running, broker: Any) -> dict[str, Any]:
    """ルールで led_grow 700・auto、manual で fan_main 300 にしておく。"""
    wait_online(running, MQTT_DEVICE)
    wait_record(running, lambda rs: led_700(rs, 0), 10, "ルールで led_grow が 700・auto")
    request_id = send_request(
        broker,
        {
            "kind": "manual",
            "target": MQTT_DEVICE,
            "op": "set_actuator",
            "args": {"id": "fan_main", "level": 300},
            "lease_s": 60,
        },
    )
    acks = wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)
    assert acks[-1].payload["status"] == "done", [a.to_json() for a in acks]
    done = acks[-1].received_mono
    wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(after(rs, done), MQTT_DEVICE, "fan_main")
            if (lv, o) == (300, "manual")
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "fan_main が 300・manual",
    )
    return {"request_id": request_id}


def check_restart(
    running: Running, killed: float, started: float, old: str, reason: str, log: str
) -> dict[str, Any]:
    window = after(running.observer.records, killed)
    offline = states(window, MQTT_DEVICE, "offline")
    assert len(offline) == 1 and offline[0].message and offline[0].message["boot_id"] == old, [
        o.to_json() for o in offline
    ]
    assert offline[0].received_mono - killed <= LWT_TIMEOUT_S
    boot = wait_record(
        running,
        lambda rs: [
            b
            for b in boot_events(after(rs, killed), MQTT_DEVICE)
            if b.message and b.message["boot_id"] != old
        ],
        RESTART_TO_BOOT_S,
        "起動し直した mcu-cpp-01 の BOOT",
    )
    assert boot.message is not None
    new = str(boot.message["boot_id"])
    online = [
        s
        for s in states(after(running.observer.records, killed), MQTT_DEVICE, "online")
        if s.message and s.message["boot_id"] == new
    ]
    assert online and online[0].index < boot.index, (online[:1], boot.to_json())
    assert boot.payload["detail"]["reset_reason"] == reason, boot.to_json()
    boots = [
        b
        for b in boot_events(running.observer.records, MQTT_DEVICE)
        if b.message and b.message["boot_id"] == new
    ]
    assert len(boots) == 1, [b.to_json() for b in boots]
    back = wait_record(
        running,
        lambda rs: gw_device_events(after(rs, killed), "DEVICE_ONLINE", MQTT_DEVICE),
        5,
        "DEVICE_ONLINE",
    )
    went = gw_device_events(after(running.observer.records, killed), "DEVICE_OFFLINE", MQTT_DEVICE)
    assert len(went) == 1 and went[0].index < back.index, [e.to_json() for e in went]
    # seq は新しい boot_id で 0 から数え直す（第3章 seq「再起動で0に戻る」）：最初の state と event（BOOT）は seq 0
    new_seqs = {
        kind: [
            int(r.message["seq"])
            for r in by_kind(running.observer.records, MQTT_DEVICE, kind)
            if r.message and r.message["boot_id"] == new and not r.retain and r.raw
        ][:1]
        for kind in ("state", "event")
    }
    assert new_seqs == {"state": [0], "event": [0]}, new_seqs
    # 出力：作品02 は 0 から始め、led_grow はルールの更新で 700・auto に戻る。fan_main は 0・none（manual のリースは戻らない）
    # 戻るまでの上限：次の更新（lease_s/3）＋ telemetry の周期＋余裕
    led = wait_record(
        running,
        lambda rs: led_700(rs, online[0].received_mono),
        RENEW_S + TELEMETRY_PERIOD_S + MARGIN_S,
        "led_grow が 700・auto に戻る",
    )
    renewed = [
        c
        for c in cmds_to(
            after(running.observer.records, online[0].received_mono), MQTT_DEVICE, "led_grow"
        )
        if (c.payload.get("origin") or {}).get("ref") == RULE
        and c.received_mono <= led.received_mono
    ]
    assert renewed and cmd_acks(
        running.observer.records, MQTT_DEVICE, renewed[0].payload["cmd_id"]
    ), "更新の指令と ack がない"
    wait_until_mono(running, led.received_mono + RENEW_S, "戻ったあとの telemetry")
    fan = actuator_levels(
        after(running.observer.records, online[0].received_mono), MQTT_DEVICE, "fan_main"
    )
    assert fan and all((lv, o) == (0, "none") for _, lv, o in fan), sorted(
        {(lv, o) for _, lv, o in fan}
    )
    led_all = actuator_levels(
        after(running.observer.records, online[0].received_mono), MQTT_DEVICE, "led_grow"
    )
    rule_cmds = [
        c
        for c in cmds_to(after(running.observer.records, killed), MQTT_DEVICE, "led_grow")
        if (c.payload.get("origin") or {}).get("ref") == RULE
    ]
    cmd_results = []
    for c in rule_cmds:
        a = cmd_acks(running.observer.records, MQTT_DEVICE, c.payload["cmd_id"])
        cmd_results.append(
            {"t": round(c.received_mono - killed, 2), "ack": [x.payload["status"] for x in a]}
        )
    return {
        "old_boot_id": old,
        "new_boot_id": new,
        "offline_after_kill_s": round(offline[0].received_mono - killed, 2),
        "online_after_start_s": round(online[0].received_mono - started, 2),
        "boot_after_online_s": round(boot.received_mono - online[0].received_mono, 3),
        "boot_detail": boot.payload["detail"],
        "device_offline": [round(e.received_mono - killed, 2) for e in went],
        "device_online_after_start_s": round(back.received_mono - started, 2),
        "first_seq": new_seqs,
        "led_700_after_online_s": round(led.received_mono - online[0].received_mono, 2),
        "led_first": [(lv, o) for _, lv, o in led_all[:3]],
        "fan_after_online": sorted({(lv, o) for _, lv, o in fan}),
        "rule_cmds_after_kill": cmd_results,
        "work02_log": log,
    }


def test_kill_and_restart_immediately(running: Running, broker: Any) -> None:
    prepare(running, broker)
    old = online_boot_id(running)
    killed = running.system.stop(MQTT_DEVICE, "KILL")
    started = time.monotonic()
    running.system.start(
        MQTT_DEVICE,
        IOTSI_MCU_CPP_01_LOG=str(LOG_DIR / "mcu-cpp-01-a.jsonl"),
        MCU_CPP_01_RESET_REASON="power_on",
    )
    running.report["a_immediate"] = check_restart(
        running, killed, started, old, "power_on", "mcu-cpp-01-a.jsonl"
    )


def test_kill_wait_lwt_then_restart(running: Running, broker: Any) -> None:
    prepare(running, broker)
    old = online_boot_id(running)
    killed = running.system.stop(MQTT_DEVICE, "KILL")
    wait_record(
        running, lambda rs: states(after(rs, killed), MQTT_DEVICE, "offline"), LWT_TIMEOUT_S, "LWT"
    )
    wait_record(
        running,
        lambda rs: gw_device_events(after(rs, killed), "DEVICE_OFFLINE", MQTT_DEVICE),
        3,
        "DEVICE_OFFLINE",
    )
    wait_until_mono(running, killed + DOWN_S, f"止めて {DOWN_S} 秒")
    started = time.monotonic()
    running.system.start(
        MQTT_DEVICE,
        IOTSI_MCU_CPP_01_LOG=str(LOG_DIR / "mcu-cpp-01-b.jsonl"),
        MCU_CPP_01_RESET_REASON="watchdog",
    )
    running.report["b_after_lwt"] = check_restart(
        running, killed, started, old, "watchdog", "mcu-cpp-01-b.jsonl"
    )


def test_common_checks(running: Running) -> None:
    assert_schema_and_topics(running.observer.records)
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    running.report["gaps"] = gaps
    assert not acl_denials(running.system.mosquitto_log())
    boot_ids = {
        str(r.message["boot_id"])
        for r in states(running.observer.records, MQTT_DEVICE, "online")
        if r.message
    }
    assert len(boot_ids) == 3, boot_ids
