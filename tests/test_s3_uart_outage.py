"""S3 UART の断と回復：自前の中継を切り、断の間のバイトを両方向とも捨てる（CLAUDE.md、P2 論点1の決定 B）。

作品01 は既定（25℃）。断の長さは P2 の決定（論点2-3）で 3秒から離した2通り：
  短い断 1.5秒：mcu-c-01 は offline にならない（第7章：HEARTBEAT が3秒途絶えたら offline）
  長い断 15秒 ：3秒＋余裕で offline（bridged_by）。作品01 は10秒で手動指定を解除して UPSTREAM_LOST を送る
                （作品01 FR-14）が、その EVENT は断の間に送るので線の上で失われる
回復（v0.2.6 第7章「変換の決め事（v0.2.6）」）：
  #54：作品01 は上位の HEARTBEAT が戻ったら UPSTREAM_LOST を新しいフレーム（EVENT の次の seq、その時点の uptime_ms）で
       送り直してから UPSTREAM_RESTORED を送る。MQTT でも LOST → RESTORED の順で1件ずつ届く
  #56：作品03 は最初の有効なフレームで GET_STATUS を出し、受けた STATE で online（bridged_by）→ DEVICE_ONLINE。
       STATE までは offline のままだが、同じ起動なので TELEMETRY・EVENT は普段どおり変換する。
       上限は、最初のフレームまで HEARTBEAT の周期（1秒）＋ GET_STATUS の再送を含めた最長8秒
断の最中の request：
  断の1秒後（offline の前）：2秒×3回の再送（第4章）を使い切って failed（reason は作品03 #22 の target_offline）
  断の6秒後（offline の後）：指令を作らず rejected（target_offline。作品03 #22）
本物の作品04（P5）：上の確認（代役）のあとで作品04 を起動し、もう一度 15秒の断を作って、断の1秒後・6秒後の要求を作品04 の API から出す。
  作品04 は対象が offline でも送り（判断は作品03。作品04 詳細設計 第6章）、GET /api/v1/requests/{id} の状態・理由が線の上の
  request/ack の最終結果と一致する（1秒後は failed・target_offline、6秒後は rejected・target_offline）
"""

from __future__ import annotations

import itertools
import time
from typing import Any

from tests.conftest import Running
from tests.support.app01 import send_request
from tests.support.checks import (
    APP,
    GATEWAY,
    UART_DEVICE,
    UART_EVENT_UPSTREAM_LOST,
    UART_OP_SET_FAN_OVERRIDE,
    acl_denials,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    events,
    gw_device_events,
    states,
    wait_boot,
    wait_final_request_ack,
    wait_online,
    wait_record,
    wait_until_mono,
)
from tests.support.observer import Record, by_kind

LOG = "mcu-c-01.jsonl"
SHORT_CUT_S = 1.5
LONG_CUT_S = 15.0
OFFLINE_AFTER_S = 3.0  # 第7章：HEARTBEAT が3秒途絶えたら offline
UPSTREAM_LOST_AFTER_MS = 10_000  # 第7章・作品01 FR-14：10秒途絶えたら手動指定の解除と UPSTREAM_LOST
CMD_RETRY_INTERVAL_S = 2.0  # 第4章：ACK まで2秒
CMD_RETRIES = 3  # 第4章：同じ cmd_ref で最大3回
MARGIN_S = 1.5
HEARTBEAT_S = 1.0  # 第7章：HEARTBEAT は双方向1秒周期
GET_STATUS_LONGEST_S = 8.0  # v0.2.6 #56：STATE が返れば最長8秒で online
RECOVERY_LIMIT_S = HEARTBEAT_S + GET_STATUS_LONGEST_S + MARGIN_S
UART_OP_GET_STATUS = 0x10  # 第7章 op


def mcu(records: list[Record], kind: str) -> list[Record]:
    return [r for r in by_kind(records, UART_DEVICE, kind) if not r.retain]


def relay_log(running: Running) -> list[dict[str, Any]]:
    return running.system.jsonl("uart-relay.jsonl")


def cut_for(running: Running, seconds: float) -> tuple[float, float]:
    """中継を seconds 秒だけ切る（刺激そのものの長さなので固定の時間で待つ）。切った・つないだ時刻（monotonic）を返す。"""
    cut = running.system.relay.cut()
    time.sleep(seconds)
    connected = running.system.relay.connect()
    return float(cut["mono"]), float(connected["mono"])


def test_short_outage_keeps_mcu_c_01_online(running: Running) -> None:
    wait_online(running, UART_DEVICE)
    wait_boot(running, UART_DEVICE)
    start, end = cut_for(running, SHORT_CUT_S)
    # 断の始まりから「3秒＋余裕」までと、回復後の telemetry を見届ける
    wait_until_mono(running, start + OFFLINE_AFTER_S + MARGIN_S, "短い断から3秒＋余裕")
    wait_record(
        running,
        lambda rs: [r for r in mcu(rs, "telemetry") if r.received_mono > end],
        5,
        "回復後の telemetry",
    )
    window = after(running.observer.records, start)
    assert not states(window, UART_DEVICE, "offline"), "短い断で offline になった"
    assert not gw_device_events(window, "DEVICE_OFFLINE", UART_DEVICE)
    cut = [e for e in relay_log(running) if e["event"] == "connect"][-1]["counters"]
    assert cut["mcu_to_gw"]["dropped_bytes"] > 0 and cut["gw_to_mcu"]["dropped_bytes"] > 0, cut
    running.report["short_cut"] = {"seconds": round(end - start, 2), "counters": cut}


def test_long_outage_offline_lost_and_restored(running: Running, broker: Any) -> None:
    wait_online(running, UART_DEVICE)
    # 断の前に手動指定（fan_main 400、lease 60秒）を入れておく。10秒の上位断で作品01 が解除するのを確かめる
    manual = send_request(
        broker,
        {
            "kind": "manual",
            "target": UART_DEVICE,
            "op": "set_actuator",
            "args": {"id": "fan_main", "level": 400},
            "lease_s": 60,
        },
    )
    assert wait_final_request_ack(running, manual, 10)[-1].payload["status"] == "done"

    cut = running.system.relay.cut()
    start = float(cut["mono"])
    # 断の1秒後（offline の前）と6秒後（offline の後）に request を出す
    wait_until_mono(running, start + 1.0, "断の1秒後")
    during = send_request(
        broker,
        {
            "kind": "manual",
            "target": UART_DEVICE,
            "op": "set_actuator",
            "args": {"id": "fan_main", "level": 500},
            "lease_s": 60,
        },
    )
    offline = wait_record(
        running,
        lambda rs: states(after(rs, start), UART_DEVICE, "offline"),
        OFFLINE_AFTER_S + 5,
        "mcu-c-01 の offline",
    )
    wait_until_mono(running, start + 6.0, "断の6秒後")
    rejected_id = send_request(
        broker,
        {
            "kind": "manual",
            "target": UART_DEVICE,
            "op": "set_actuator",
            "args": {"id": "fan_main", "level": 600},
            "lease_s": 60,
        },
    )
    rejected = wait_final_request_ack(running, rejected_id, 5)
    # 再送を使い切るまで待つ（最初の送信＋3回の再送、それぞれ2秒）
    failed = wait_final_request_ack(running, during, (1 + CMD_RETRIES) * CMD_RETRY_INTERVAL_S + 5)
    wait_until_mono(running, start + LONG_CUT_S, "長い断の終わり")
    connected = running.system.relay.connect()
    end = float(connected["mono"])
    online = wait_record(
        running,
        lambda rs: states(after(rs, end), UART_DEVICE, "online"),
        RECOVERY_LIMIT_S,
        "回復後の mcu-c-01 の online",
    )
    device_online = wait_record(
        running,
        lambda rs: gw_device_events(after(rs, end), "DEVICE_ONLINE", UART_DEVICE),
        5,
        "DEVICE_ONLINE",
    )
    restored = wait_record(
        running,
        lambda rs: events(after(rs, end), UART_DEVICE, "UPSTREAM_RESTORED"),
        RECOVERY_LIMIT_S,
        "UPSTREAM_RESTORED",
    )

    # ---- offline：断の始まりから3秒＋余裕のうちに、bridged_by 付きで（第7章 v0.2.1、第5章）
    offline_after = offline.received_mono - start
    assert OFFLINE_AFTER_S - 1.0 <= offline_after <= OFFLINE_AFTER_S + MARGIN_S, offline_after
    assert offline.payload.get("bridged_by") == GATEWAY and offline.retain is False, (
        offline.to_json()
    )
    assert gw_device_events(after(running.observer.records, start), "DEVICE_OFFLINE", UART_DEVICE)
    # ---- 回復：同じ boot_id の online、UPSTREAM_RESTORED（code 8、info）
    assert (
        online.message
        and offline.message
        and online.message["boot_id"] == offline.message["boot_id"]
    )
    assert online.payload.get("bridged_by") == GATEWAY
    assert restored.payload["severity"] == "info", restored.to_json()
    # #56：online の state のあとに DEVICE_ONLINE。最初の有効なフレームのあと GET_STATUS で STATE を求めた
    assert online.index < device_online.index, (online.to_json(), device_online.to_json())
    get_status = [
        e
        for e in relay_log(running)
        if e["event"] == "frame"
        and e.get("type") == "CMD"
        and e.get("op") == UART_OP_GET_STATUS
        and end <= e["mono"] <= online.received_mono
    ]
    assert get_status and all(e["status"] == "relayed" for e in get_status), get_status
    # #56：STATE を待つ間も同じ起動の telemetry は変換する（online より前に届いた分を数える）
    before_online = [
        r for r in mcu(after(running.observer.records, end), "telemetry") if r.index < online.index
    ]
    assert all(
        r.message and r.message["boot_id"] == online.message["boot_id"] for r in before_online
    )

    # ---- 作品01：最後の HEARTBEAT から10秒で手動指定を解除し UPSTREAM_LOST（FR-14）。LOST は線の上で失われる
    rows = running.system.jsonl(LOG)
    lost = [
        r
        for r in rows
        if r.get("kind") == "tx"
        and r.get("type") == "EVENT"
        and int(r["fields"]["code"]) == UART_EVENT_UPSTREAM_LOST
    ]
    assert len(lost) == 2, lost  # 断の間の1件と、回復時に送り直した1件（#54）
    last_hb = max(
        r["t_ms"]
        for r in rows
        if r.get("kind") == "rx" and r.get("type") == "HEARTBEAT" and r["t_ms"] < lost[0]["t_ms"]
    )
    lost_after_ms = lost[0]["t_ms"] - last_hb
    assert UPSTREAM_LOST_AFTER_MS <= lost_after_ms <= UPSTREAM_LOST_AFTER_MS + 200, lost_after_ms
    fan_after = [r for r in rows if r.get("kind") == "fan" and r["t_ms"] >= lost[0]["t_ms"] - 50]
    assert fan_after and fan_after[0]["pm"] == 0, fan_after[
        :3
    ]  # 25℃ の NORMAL の自律制御は 0（作品01 README）
    lost_frames = [
        e
        for e in relay_log(running)
        if e["event"] == "frame" and e.get("code") == UART_EVENT_UPSTREAM_LOST
    ]
    assert [e["status"] for e in lost_frames] == ["dropped", "relayed"], lost_frames
    # #54：送り直した LOST は新しいフレーム（EVENT の次の seq、その時点の uptime_ms）
    assert lost[1]["seq"] == lost[0]["seq"] + 1 and lost[1]["t_ms"] > lost[0]["t_ms"], lost
    # MQTT：回復後に LOST（warning）→ RESTORED の順に1件ずつ。seq は作品01 の EVENT の seq（第7章 seq）
    mqtt_lost = events(running.observer.records, UART_DEVICE, "UPSTREAM_LOST")
    assert len(mqtt_lost) == 1 and mqtt_lost[0].received_mono >= end, [
        r.to_json() for r in mqtt_lost
    ]
    assert mqtt_lost[0].payload["severity"] == "warning", mqtt_lost[0].to_json()
    assert mqtt_lost[0].index < restored.index, (mqtt_lost[0].to_json(), restored.to_json())
    assert int(mqtt_lost[0].message["seq"]) == lost[1]["seq"], (mqtt_lost[0].to_json(), lost[1])
    assert int(restored.message["seq"]) == lost[1]["seq"] + 1, restored.to_json()

    # ---- 断の最中の request（第4章、作品03 #22）
    statuses = [a.payload["status"] for a in failed]
    assert statuses[-1] == "failed" and failed[-1].payload["reason"] == "target_offline", [
        a.to_json() for a in failed
    ]
    assert [a.payload["status"] for a in rejected] == ["rejected"], [a.to_json() for a in rejected]
    assert rejected[0].payload["reason"] == "target_offline", rejected[0].to_json()
    # 線の上の CMD：同じ cmd_ref で最初の送信＋3回の再送、2秒おき（中継が捨てたフレームとして記録される）
    cmds = [
        e
        for e in relay_log(running)
        if e["event"] == "frame"
        and e["type"] == "CMD"
        and e.get("op") == UART_OP_SET_FAN_OVERRIDE
        and start <= e["mono"] <= end
    ]
    refs = {e["cmd_ref"] for e in cmds}
    assert len(refs) == 1 and len(cmds) == 1 + CMD_RETRIES, cmds
    intervals = [round(b["mono"] - a["mono"], 2) for a, b in itertools.pairwise(cmds)]
    assert all(abs(i - CMD_RETRY_INTERVAL_S) < 0.5 for i in intervals), intervals
    assert all(e["status"] == "dropped" for e in cmds), cmds
    command_failed = [
        e
        for e in events(running.observer.records, GATEWAY, "COMMAND_FAILED")
        if (e.payload.get("detail") or {}).get("cmd_id") == failed[-1].payload.get("cmd_id")
    ]
    assert command_failed and command_failed[0].payload["detail"].get("reason") == "timeout", (
        command_failed
    )

    stats = [e for e in relay_log(running) if e["event"] == "connect"][-1]["counters"]
    running.report["long_cut"] = {
        "seconds": round(end - start, 2),
        "offline_after_s": round(offline_after, 2),
        "online_after_reconnect_s": round(online.received_mono - end, 2),
        "device_online_after_reconnect_s": round(device_online.received_mono - end, 2),
        "get_status_frames": len(get_status),
        "telemetry_before_online": len(before_online),
        "lost_seqs": [lost[0]["seq"], lost[1]["seq"]],
        "upstream_lost_after_last_heartbeat_ms": lost_after_ms,
        "cmd_retry_intervals_s": intervals,
        "request_during_cut": statuses,
        "request_after_offline": [a.payload["status"] for a in rejected],
        "relay_counters": stats,
    }


def test_resync_after_cut_and_common_checks(running: Running) -> None:
    """切れたフレームのあとも COBS と CRC で立て直し、変換を続ける（第7章 フレーム構造）。欠番は断の間に
    捨てたフレームだけ（第5章 欠損）。全メッセージが Schema に適合し、重複がなく、ACL の拒否がない。"""
    log = relay_log(running)
    lost_frames = {
        (
            "telemetry"
            if e["type"] == "TELEMETRY"
            else "event"
            if e["type"] == "EVENT"
            else "state",
            e["seq"],
        )
        for e in log
        if e["event"] == "frame"
        and e["dir"] == "mcu_to_gw"
        and e["status"] in ("dropped", "partial")
        and e["type"] in ("TELEMETRY", "EVENT", "STATE")
    }
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    mcu_gaps = {
        (key.split("/", 2)[2], s)
        for key, seqs in gaps.items()
        if key.startswith(UART_DEVICE + "/")
        for s in seqs
    }
    assert mcu_gaps <= lost_frames, sorted(mcu_gaps - lost_frames)
    partial = [e for e in log if e["event"] == "frame" and e["status"] == "partial"]
    stats = running.system.gwctl("stats")
    running.report["resync"] = {
        "partial_frames": [{k: e.get(k) for k in ("dir", "type", "seq")} for e in partial],
        "mcu_c_01_gaps": sorted(mcu_gaps),
        "gw_stats_uart": {k: v for k, v in (stats.get("result") or {}).items() if "uart" in k},
    }
    # 回復後も変換が続いている：最後につないだあとの telemetry が届く（周期1秒＋余裕で待つ）
    reconnected = float([e for e in log if e["event"] == "connect"][-1]["mono"])
    wait_record(
        running,
        lambda rs: [r for r in mcu(rs, "telemetry") if r.received_mono > reconnected],
        HEARTBEAT_S + MARGIN_S,
        "最後につないだあとの mcu-c-01 の telemetry",
    )
    running.report["observed_messages"] = assert_schema_and_topics(running.observer.records)
    assert not acl_denials(running.system.mosquitto_log())


def test_app04_requests_during_long_outage(running: Running) -> None:
    """作品04 の API から、断の1秒後と6秒後に mcu-c-01 への要求を出す。線の上の request/ack は代役のときと同じで
    （failed・target_offline と rejected・target_offline）、作品04 の要求の状態・理由はその最終結果と同じ。"""
    app04 = running.app04
    app04.start()
    wait_online(running, APP)
    wait_online(running, UART_DEVICE)

    def fan(level: int) -> str:
        return app04.request(UART_DEVICE, "set_actuator", {"id": "fan_main", "level": level}, 60)

    cut = running.system.relay.cut()
    start = float(cut["mono"])
    try:
        wait_until_mono(running, start + 1.0, "断の1秒後")
        during = fan(500)
        wait_record(
            running,
            lambda rs: states(after(rs, start), UART_DEVICE, "offline"),
            OFFLINE_AFTER_S + 5,
            "mcu-c-01 の offline",
        )
        wait_until_mono(running, start + 6.0, "断の6秒後")
        after_offline = fan(600)
        rejected = wait_final_request_ack(running, after_offline, 5)
        failed = wait_final_request_ack(
            running, during, (1 + CMD_RETRIES) * CMD_RETRY_INTERVAL_S + 5
        )
        wait_until_mono(running, start + LONG_CUT_S, "長い断の終わり")
    finally:
        connected = running.system.relay.connect()
    end = float(connected["mono"])
    results = {}
    for request_id, acks, expected in (
        (during, failed, ("failed", "target_offline")),
        (after_offline, rejected, ("rejected", "target_offline")),
    ):
        final = acks[-1].payload
        assert (final["status"], final["reason"]) == expected, [a.to_json() for a in acks]
        record = app04.wait_request(request_id, 5)
        assert (record["status"], record["reason"]) == (final["status"], final["reason"]), (
            record,
            final,
        )
        assert record["cmd_id"] == final.get("cmd_id"), (record, final)
        results[expected[0]] = {k: record[k] for k in ("status", "reason", "attempts")}
    wait_record(
        running,
        lambda rs: states(after(rs, end), UART_DEVICE, "online"),
        RECOVERY_LIMIT_S,
        "回復後の mcu-c-01 の online",
    )
    running.report["app04_long_cut"] = results
    assert_schema_and_topics(running.observer.records)
    assert_no_duplicates_and_increasing(running.observer.records)
    assert not acl_denials(running.system.mosquitto_log())
