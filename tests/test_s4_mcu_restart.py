"""S4 作品01（mcu-c-01）の再起動：プロセスを止めて起動し直す（CLAUDE.md「障害の再現」）。

止めている時間は P2 の決定（論点2-3、open-questions #4）で 3秒（第7章：HEARTBEAT が3秒途絶えたら offline）から離した2通り：
  0.5秒：リセット要因 power_on、別の CSV（30℃）。mcu-c-01 は offline にならない
  6秒  ：リセット要因 watchdog（作品01 README の MCU_C_01_RESET_REASON）。offline（bridged_by）→ online
どちらも：
  - 起動し直した作品01 は STATE → BOOT の順に送り（第7章 v0.2.1「STATE待ち」、作品01 FR-12）、
    gw-01 は新しい boot_id の online の state → BOOT を発行する。BOOT の detail.reset_reason は
    UART の BOOT の from を値の対応表で変換したもの（第7章、v0.2.2 #38、v0.2.5 #52）
  - seq は新しい boot_id で数え直す（第3章 seq：boot_id ごと）。MQTT の seq は UART の seq そのもの（第7章「seq」）
  - (device_id, boot_id, kind, seq) の重複がなく、mcu-c-01 に欠番がない（第5章）
刺激は作品01 の起動時の CSV だけで入れる（P2 決定事項1）。
"""

from __future__ import annotations

import time
from typing import Any

from tests.conftest import Running
from tests.support.checks import (
    GATEWAY,
    UART_DEVICE,
    UART_EVENT_BOOT,
    UART_RESET_REASON,
    acl_denials,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    boot_events,
    gw_device_events,
    quantization_width,
    states,
    wait_boot,
    wait_online,
    wait_record,
    wait_until_mono,
)
from tests.support.observer import Record, by_kind
from tests.support.system import LOG_DIR

FIRST_LOG = "mcu-c-01.jsonl"
QUICK_LOG = "mcu-c-01-quick.jsonl"
WATCHDOG_LOG = "mcu-c-01-watchdog.jsonl"
QUICK_DOWN_S = 0.5
LONG_DOWN_S = 6.0
OFFLINE_AFTER_S = 3.0  # 第7章：HEARTBEAT が3秒途絶えたら offline
MARGIN_S = 1.5
HEARTBEAT_S = (
    1.0  # 第7章：HEARTBEAT は1秒周期。止める直前の最後のフレームは、止める時刻より最大1秒前
)
OFFLINE_EARLIEST_S = OFFLINE_AFTER_S - HEARTBEAT_S - 0.2
# 作品01 の INIT は最長2秒（作品01 FR-12）。STATE はその後。起動を待つ時間（proc.sh）も含めた上限
RESTART_TO_BOOT_S = 10.0
QUICK_TEMP_C = 30.0
QUICK_SCENARIO = f"t_ms,temp_c,event\n0,{QUICK_TEMP_C},\n"
QUICK_STEADY_FROM_MS = 2_000  # フィルタが落ち着くまで（S2 と同じ）


def mcu(records: list[Record], kind: str) -> list[Record]:
    return [r for r in by_kind(records, UART_DEVICE, kind) if not r.retain]


def first_state_boot_id(running: Running, log: str) -> str:
    rows = [
        r for r in running.system.jsonl(log) if r.get("kind") == "tx" and r.get("type") == "STATE"
    ]
    assert rows, f"{log} に STATE の送信がない"
    return str(rows[0]["fields"]["boot_id"]).lower()


def uart_boot_order(running: Running, log: str) -> tuple[list[str], int]:
    """作品01 のログの最初の2つの送信フレームの種別と、BOOT の from（リセット要因の番号）。"""
    tx = [
        r
        for r in running.system.jsonl(log)
        if r.get("kind") == "tx" and r.get("type") != "HEARTBEAT"
    ]
    first_two = [r["type"] for r in tx[:2]]
    boots = [r for r in tx if r["type"] == "EVENT" and int(r["fields"]["code"]) == UART_EVENT_BOOT]
    assert boots, f"{log} に BOOT の送信がない"
    return first_two, int(boots[0]["fields"]["from"])


def restart(running: Running, down_s: float, log: str, **env: str) -> tuple[float, float]:
    """作品01 を SIGTERM で止め、down_s 秒（刺激そのものの長さなので固定の時間）おいて起動し直す。
    止めた時刻と、起動し直した時刻（どちらも monotonic）を返す。"""
    stopped = running.system.stop(UART_DEVICE)
    wait_until_mono(running, stopped + down_s, f"作品01 を止めて {down_s} 秒")
    started = time.monotonic()
    running.system.start(UART_DEVICE, IOTSI_MCU_C_01_LOG=str(LOG_DIR / log), **env)
    return stopped, started


def check_new_boot(
    running: Running, since: float, old_boot_id: str, log: str, reason: str
) -> dict[str, Any]:
    """since より後に、新しい boot_id の online の state → BOOT（reset_reason）が届き、seq が数え直されている。"""
    boot = wait_record(
        running,
        lambda rs: [
            b
            for b in boot_events(after(rs, since), UART_DEVICE)
            if b.message and b.message["boot_id"] != old_boot_id
        ],
        RESTART_TO_BOOT_S,
        "起動し直した mcu-c-01 の BOOT",
    )
    assert boot.message is not None
    new_boot_id = str(boot.message["boot_id"])
    assert new_boot_id == first_state_boot_id(running, log), (
        "BOOT の boot_id が新しい STATE の boot_id と違う"
    )
    # UART：STATE → BOOT、BOOT の from がリセット要因
    first_two, reason_code = uart_boot_order(running, log)
    assert first_two == ["STATE", "EVENT"], first_two
    assert UART_RESET_REASON[reason_code] == reason, (reason_code, reason)
    # MQTT：新しい boot_id の online の state が BOOT より先。BOOT の detail は reset_reason だけ
    online = [
        s
        for s in states(after(running.observer.records, since), UART_DEVICE, "online")
        if s.message and s.message["boot_id"] == new_boot_id
    ]
    assert online and online[0].index < boot.index, (online[:1], boot.to_json())
    assert online[0].payload.get("bridged_by") == GATEWAY, online[0].to_json()
    assert boot.payload.get("detail") == {"reset_reason": reason}, boot.to_json()
    # seq は新しい boot_id で数え直す：最初の state・event の seq は作品01 が送った STATE・EVENT の最初の seq
    rows = [r for r in running.system.jsonl(log) if r.get("kind") == "tx"]
    first_state_seq = next(int(r["seq"]) for r in rows if r["type"] == "STATE")
    first_event_seq = next(int(r["seq"]) for r in rows if r["type"] == "EVENT")
    assert online[0].message and int(online[0].message["seq"]) == first_state_seq, (
        online[0].to_json(),
        first_state_seq,
    )
    assert int(boot.message["seq"]) == first_event_seq, (boot.to_json(), first_event_seq)
    return {
        "new_boot_id": new_boot_id,
        "online_after_stop_s": round(online[0].received_mono - since, 2),
        "boot_after_stop_s": round(boot.received_mono - since, 2),
        "first_seq": {"state": first_state_seq, "event": first_event_seq},
    }


def current_boot_id(running: Running) -> str:
    online = states(running.observer.records, UART_DEVICE, "online")
    assert online and online[-1].message
    return str(online[-1].message["boot_id"])


def test_quick_restart_power_on_stays_online(running: Running) -> None:
    wait_online(running, UART_DEVICE)
    wait_boot(running, UART_DEVICE)
    old = current_boot_id(running)
    csv = LOG_DIR / "scenario-s4_mcu_restart-quick.csv"
    csv.write_text(QUICK_SCENARIO, encoding="utf-8")
    stopped, started = restart(
        running,
        QUICK_DOWN_S,
        QUICK_LOG,
        MCU_C_01_RESET_REASON="power_on",
        IOTSI_MCU_C_01_SCENARIO=str(csv),
    )
    result = check_new_boot(running, stopped, old, QUICK_LOG, "power_on")
    # 止めてから「3秒＋余裕」は offline にならない（第7章）
    wait_until_mono(running, stopped + OFFLINE_AFTER_S + MARGIN_S, "止めてから3秒＋余裕")
    window = after(running.observer.records, stopped)
    assert not states(window, UART_DEVICE, "offline"), "0.5秒の停止で offline になった"
    assert not gw_device_events(window, "DEVICE_OFFLINE", UART_DEVICE)
    # 新しい CSV（30℃）が効いている：新しい boot_id の telemetry が 30℃ と量子化の幅で一致
    new_boot_id = result["new_boot_id"]

    def steady(rs: list[Record]) -> list[Record]:
        return [
            r
            for r in mcu(rs, "telemetry")
            if r.message
            and r.message["boot_id"] == new_boot_id
            and int(r.message["uptime_ms"]) >= QUICK_STEADY_FROM_MS
        ]

    wait_record(running, steady, 10, "新しい CSV の温度の telemetry")
    for record in steady(running.observer.records):
        reading = next(r for r in record.payload["readings"] if r["channel"] == "temp_board")
        assert abs(reading["value"] - QUICK_TEMP_C) <= quantization_width(QUICK_TEMP_C), (
            record.to_json()
        )
    running.report["quick_restart"] = {"down_s": round(started - stopped, 2), **result}


def test_long_restart_watchdog_offline_then_online(running: Running) -> None:
    wait_online(running, UART_DEVICE)
    old = current_boot_id(running)
    stopped, started = restart(running, LONG_DOWN_S, WATCHDOG_LOG, MCU_C_01_RESET_REASON="watchdog")
    window = after(running.observer.records, stopped)
    offline = states(window, UART_DEVICE, "offline")
    assert len(offline) == 1, [o.to_json() for o in offline]
    offline_after = offline[0].received_mono - stopped
    assert OFFLINE_EARLIEST_S <= offline_after <= OFFLINE_AFTER_S + MARGIN_S, offline_after
    assert offline[0].payload.get("bridged_by") == GATEWAY, offline[0].to_json()
    # offline の state は止める前の boot_id のまま（第5章：offline は登録時点の値）
    assert offline[0].message and offline[0].message["boot_id"] == old, offline[0].to_json()
    assert gw_device_events(window, "DEVICE_OFFLINE", UART_DEVICE)
    result = check_new_boot(running, stopped, old, WATCHDOG_LOG, "watchdog")
    back = wait_record(
        running,
        lambda rs: gw_device_events(after(rs, started), "DEVICE_ONLINE", UART_DEVICE),
        5,
        "DEVICE_ONLINE",
    )
    running.report["watchdog_restart"] = {
        "down_s": round(started - stopped, 2),
        "offline_after_stop_s": round(offline_after, 2),
        "device_online_after_start_s": round(back.received_mono - started, 2),
        **result,
    }


def test_common_checks(running: Running) -> None:
    """全メッセージが Schema に適合し、重複がなく、mcu-c-01 の seq に欠番がない。ACL の拒否もない（第1〜5章・第8章）。"""
    assert_schema_and_topics(running.observer.records)
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    mcu_gaps = {k: v for k, v in gaps.items() if k.startswith(UART_DEVICE + "/")}
    assert not mcu_gaps, mcu_gaps
    boot_ids = {
        str(r.message["boot_id"])
        for r in states(running.observer.records, UART_DEVICE, "online")
        if r.message
    }
    assert len(boot_ids) == 3, (
        boot_ids
    )  # 最初の起動と、起動し直した2回（それぞれの online の state）
    assert not acl_denials(running.system.mosquitto_log())
    running.report["gaps"] = gaps
