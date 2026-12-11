"""S7 再送と重複排除：作品02 を SIGSTOP／SIGCONT して応答なしを作る（P3 決定事項3）。

作品02 の MQTT の keepalive は 10秒（作品02 src/app/node.hpp）なので、止めてから約15秒（1.5倍）で Mosquitto が LWT を出す。
短い停止は 3秒（再送の窓 2秒×4＝8秒より短く、LWT より十分短い）、長い停止は 20秒（LWT より長い）。中間の長さは使わない。
- 短い停止：作品03 は ack が来ないので同じ cmd_id で2秒ごとに再送する（第4章 区間ごとの約束）。SIGCONT のあと作品02 は
  1回だけ実行し、重複には前回と同じ payload の ack を新しいエンベロープで返す（第4章、作品02 #28）。request/ack の done は1回
- 長い停止：cmd には expires_at＝最初の送信＋10秒が付き、再送も同じ cmd_id・同じ expires_at（v0.2.7 #60、第4章「指令の期限と、
  失敗と返したあとの実行」）。再送を使い切っても、作品03 が failed（reason target_offline、v0.2.6 #55）を返すのは
  expires_at＋2秒＝最初の送信＋12秒を過ぎてから（#60）。COMMAND_FAILED（detail.reason timeout、作品03 #25）。
  LWT で offline（第2章）、作品03 は DEVICE_OFFLINE。offline の間の request は指令を作らず rejected（target_offline。作品03 #22）。
  SIGCONT のあと作品02 はつなぎ直して online、DEVICE_ONLINE
- 長い停止のあと、ソケットに溜まっていた cmd は expires_at を過ぎて届くので、作品02 は実行せず rejected（expired）を返す
  （第3章、v0.2.7 #60。open-questions #8）。led_grow は 500 にならない
"""

from __future__ import annotations

import itertools
from datetime import datetime
from typing import Any

from tests.conftest import Running
from tests.support.app01 import send_request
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
    gw_device_events,
    live,
    states,
    wait_final_request_ack,
    wait_online,
    wait_record,
    wait_until_mono,
)
from tests.support.observer import Record, by_kind

KEEPALIVE_S = 10  # 作品02 の MQTT keepalive
LWT_AFTER_S = KEEPALIVE_S * 1.5  # MQTT 3.1.1：keepalive の1.5倍で切断とみなす
SHORT_STOP_S = 3.0
LONG_STOP_S = 20.0
RETRY_S = 2.0  # 第4章：ack まで2秒
RETRIES = 3
TELEMETRY_PERIOD_S = 1.0
MARGIN_S = 1.5
LOG = "mcu-cpp-01.jsonl"
CMD_EXPIRES_AFTER_S = 10.0  # 第4章 v0.2.7 #60：最初の送信＋10秒（再送の最大時間8秒＋余裕2秒）
CMD_TIMED_OUT_AFTER_S = 12.0  # 同：expires_at＋2秒
OBSERVER_JITTER_S = (
    0.1  # 観測者の受信時刻のゆらぎ（作品03 の送信時刻はエンベロープの ts で厳密に比べる）
)


def iso(value: str) -> datetime:
    return datetime.fromisoformat(value)  # Python 3.11 以降は末尾の Z を読める


def ts(record: Record) -> datetime:
    assert record.message
    return iso(str(record.message["ts"]))


def request_cmds(records: list[Record], request_id: str) -> list[Record]:
    return [
        c
        for c in cmds_to(records, MQTT_DEVICE)
        if (c.payload.get("origin") or {}).get("ref") == request_id
    ]


def manual(target: str, level: int, lease_s: int) -> dict[str, Any]:
    return {
        "kind": "manual",
        "target": MQTT_DEVICE,
        "op": "set_actuator",
        "args": {"id": target, "level": level},
        "lease_s": lease_s,
    }


def work02_acks(running: Running, cmd_id: str) -> list[dict[str, Any]]:
    """作品02 のログの ack（duplicate の印つき）。作品02 が実際に実行したか（duplicate: false）を見る。"""
    return [
        row
        for row in running.system.jsonl(LOG)
        if row.get("ev") == "ack" and (row.get("payload") or {}).get("cmd_id") == cmd_id
    ]


def test_short_stop_retries_and_executes_once(running: Running, broker: Any) -> None:
    wait_online(running, MQTT_DEVICE)
    stopped = running.system.signal(MQTT_DEVICE, "STOP")
    request_id = send_request(broker, manual("fan_main", 300, 9))
    wait_until_mono(running, stopped + SHORT_STOP_S, "短い停止")
    resumed = running.system.signal(MQTT_DEVICE, "CONT")
    acks = wait_final_request_ack(running, request_id, 10)
    assert [a.payload["status"] for a in acks] == ["accepted", "done"], [a.to_json() for a in acks]
    cmd_id = acks[-1].payload["cmd_id"]
    cmds = request_cmds(running.observer.records, request_id)
    assert len(cmds) >= 2 and {c.payload["cmd_id"] for c in cmds} == {cmd_id}, [
        c.to_json() for c in cmds
    ]
    intervals = [round(b.received_mono - a.received_mono, 2) for a, b in itertools.pairwise(cmds)]
    assert all(abs(i - RETRY_S) <= 0.3 for i in intervals), intervals
    # 作品02 は届いた全部に ack を返す。payload は全部同じ（前回の ack）で、エンベロープ（seq）は別
    mqtt_acks = wait_record(
        running,
        lambda rs: (
            cmd_acks(rs, MQTT_DEVICE, cmd_id)
            if len(cmd_acks(rs, MQTT_DEVICE, cmd_id)) >= len(cmds)
            else []
        ),
        5,
        "再送した数だけの cmd/ack",
    )
    all_acks = cmd_acks(running.observer.records, MQTT_DEVICE, cmd_id)
    assert len({str(a.payload) for a in all_acks}) == 1, [a.to_json() for a in all_acks]
    assert all_acks[0].payload["status"] == "done" and all_acks[0].payload["applied"] == {
        "level": 300
    }
    assert len({a.message["seq"] for a in all_acks}) == len(all_acks)
    # 実行は1回だけ（作品02 のログ：duplicate false は1件）
    executed = work02_acks(running, cmd_id)
    assert [row["duplicate"] for row in executed].count(False) == 1, executed
    # 短い停止では offline にならない
    window = after(running.observer.records, stopped)
    assert not states(window, MQTT_DEVICE, "offline") and not gw_device_events(
        window, "DEVICE_OFFLINE", MQTT_DEVICE
    )
    wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(after(rs, resumed), MQTT_DEVICE, "fan_main")
            if (lv, o) == (300, "manual")
        ],
        TELEMETRY_PERIOD_S + MARGIN_S,
        "fan_main が 300",
    )
    running.report["short_stop"] = {
        "cmds": len(cmds),
        "retry_intervals_s": intervals,
        "acks": len(all_acks),
        "executed": [row["duplicate"] for row in executed],
        "first_ack_after_cont_s": round(mqtt_acks.received_mono - resumed, 2),
    }


def test_long_stop_fails_goes_offline_and_recovers(running: Running, broker: Any) -> None:
    wait_online(running, MQTT_DEVICE)
    stopped = running.system.signal(MQTT_DEVICE, "STOP")
    request_id = send_request(broker, manual("led_grow", 500, 60))
    # 再送を使い切っても、failed（target_offline）は最初の送信＋12秒を過ぎてから
    acks = wait_final_request_ack(running, request_id, CMD_TIMED_OUT_AFTER_S + 5)
    assert [a.payload["status"] for a in acks] == ["accepted", "failed"], [
        a.to_json() for a in acks
    ]
    assert acks[-1].payload["reason"] == "target_offline", acks[-1].to_json()
    cmd_id = acks[-1].payload["cmd_id"]
    cmds = request_cmds(running.observer.records, request_id)
    assert len(cmds) == 1 + RETRIES and {c.payload["cmd_id"] for c in cmds} == {cmd_id}, [
        c.to_json() for c in cmds
    ]
    intervals = [round(b.received_mono - a.received_mono, 2) for a, b in itertools.pairwise(cmds)]
    assert all(abs(i - RETRY_S) <= 0.3 for i in intervals), intervals
    # expires_at：最初の送信＋10秒、再送も同じ値（#60）
    expires = {c.payload.get("expires_at") for c in cmds}
    assert len(expires) == 1 and None not in expires, [c.to_json() for c in cmds]
    expires_after = (iso(str(cmds[0].payload["expires_at"])) - ts(cmds[0])).total_seconds()
    assert abs(expires_after - CMD_EXPIRES_AFTER_S) <= 0.1, expires_after
    # failed は最初の送信から12秒より前に来ない（作品03 の時計ではエンベロープの ts、観測者の時計では受信時刻）
    failed_after_ts = (ts(acks[-1]) - ts(cmds[0])).total_seconds()
    failed_after_mono = acks[-1].received_mono - cmds[0].received_mono
    assert failed_after_ts >= CMD_TIMED_OUT_AFTER_S, failed_after_ts
    assert failed_after_mono >= CMD_TIMED_OUT_AFTER_S - OBSERVER_JITTER_S, failed_after_mono
    assert failed_after_mono <= CMD_TIMED_OUT_AFTER_S + MARGIN_S, failed_after_mono
    failed = [
        e
        for e in events(running.observer.records, GATEWAY, "COMMAND_FAILED")
        if e.payload["detail"].get("cmd_id") == cmd_id
    ]
    assert failed and failed[0].payload["detail"]["reason"] == "timeout", failed
    # LWT で offline、DEVICE_OFFLINE
    offline = wait_record(
        running,
        lambda rs: states(after(rs, stopped), MQTT_DEVICE, "offline"),
        LWT_AFTER_S + 5,
        "mcu-cpp-01 の LWT",
    )
    lwt_after = offline.received_mono - stopped
    assert LWT_AFTER_S - 1 <= lwt_after <= LWT_AFTER_S + 2, lwt_after
    wait_record(
        running,
        lambda rs: gw_device_events(after(rs, stopped), "DEVICE_OFFLINE", MQTT_DEVICE),
        3,
        "DEVICE_OFFLINE",
    )
    # offline の間の request は rejected（target_offline）で、指令を作らない
    rejected_id = send_request(broker, manual("fan_main", 700, 9))
    rejected = wait_final_request_ack(running, rejected_id, 5)
    assert [(a.payload["status"], a.payload["reason"]) for a in rejected] == [
        ("rejected", "target_offline")
    ], [a.to_json() for a in rejected]
    assert not request_cmds(running.observer.records, rejected_id)
    wait_until_mono(running, stopped + LONG_STOP_S, "長い停止")
    resumed = running.system.signal(MQTT_DEVICE, "CONT")
    online = wait_record(
        running,
        lambda rs: states(after(rs, resumed), MQTT_DEVICE, "online"),
        10,
        "つなぎ直した online",
    )
    wait_record(
        running,
        lambda rs: gw_device_events(after(rs, resumed), "DEVICE_ONLINE", MQTT_DEVICE),
        3,
        "DEVICE_ONLINE",
    )
    # 溜まっていた cmd は expires_at を過ぎて届くので実行されない：rejected（expired）（第3章、#60）
    wait_until_mono(
        running,
        online.received_mono + TELEMETRY_PERIOD_S + MARGIN_S,
        "つなぎ直したあとの telemetry",
    )
    executed = work02_acks(running, cmd_id)
    assert executed, "作品02 のログに溜まっていた cmd の ack がない（SIGCONT のあと処理していない）"
    assert all(
        (row["payload"]["status"], row["payload"].get("reason")) == ("rejected", "expired")
        for row in executed
    ), executed
    observed_acks = cmd_acks(running.observer.records, MQTT_DEVICE, cmd_id)
    assert all(
        (a.payload["status"], a.payload.get("reason")) == ("rejected", "expired")
        for a in observed_acks
    ), [a.to_json() for a in observed_acks]
    led = actuator_levels(after(running.observer.records, resumed), MQTT_DEVICE, "led_grow")
    assert led and all(lv != 500 for _, lv, _ in led), sorted({(lv, o) for _, lv, o in led})
    running.report["long_stop"] = {
        "retry_intervals_s": intervals,
        "expires_at_after_first_send_s": round(expires_after, 3),
        "failed_after_first_send_s": {
            "gw_ts": round(failed_after_ts, 3),
            "observed": round(failed_after_mono, 2),
        },
        "lwt_after_stop_s": round(lwt_after, 2),
        "request_after_offline": [a.payload for a in rejected],
        "online_after_cont_s": round(online.received_mono - resumed, 2),
        "buffered_cmds_after_cont": {
            "work02_acks": [
                {
                    "duplicate": row["duplicate"],
                    "status": row["payload"]["status"],
                    "reason": row["payload"].get("reason"),
                }
                for row in executed
            ],
            "observed_cmd_acks": len(observed_acks),
            "led_grow_after_cont": sorted({(lv, o) for _, lv, o in led}),
        },
    }


def test_common_checks(running: Running) -> None:
    assert_schema_and_topics(running.observer.records)
    assert_no_duplicates_and_increasing(running.observer.records)
    assert not acl_denials(running.system.mosquitto_log())
    # 同じ request_id に対する最終結果は1つだけ（この S7 では送り直しをしない）
    finals: dict[str, list[str]] = {}
    for a in by_kind(live(running.observer.records), APP, "request/ack"):
        finals.setdefault(a.payload["request_id"], []).append(a.payload["status"])
    for rid, statuses in finals.items():
        assert sum(s in ("done", "failed", "rejected") for s in statuses) == 1, (rid, statuses)
