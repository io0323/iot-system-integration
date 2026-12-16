"""S9 作品04 の取り込み：4作品を動かしたまま、作品04 の API（/api/v1）で取り込んだ内容を確かめる。

期待値の根拠は iot-common-spec v0.2.8 の節・決定番号と、作品04 の詳細設計（第4章 取り込みとデータ品質）。作品04 の実装から逆算しない。
- /readings/latest に mcu-c-01（作品01 の温度 temp_board、作品03 が変換）と mcu-cpp-01（作品02 の7チャネル）の値があり、
  線の上の telemetry と値・時刻が合う（第3章 telemetry）
- /events に作品01〜03 の BOOT がある（線の上の BOOT と msg_id が同じ）。作品04 自身の電文は取り込まない
  （作品04 詳細設計 第4章：自分の電文は判定しない）ので、app-01 の BOOT は線の上で確かめる（S1）
- /health の件数で重複・Schema 違反・時刻ずれが0（第5章、作品04 詳細設計 第4章「件数の公開」）
- gw-01 を SIGKILL すると LWT で gw-01 は offline、mcu-c-01 は「不明」（bridged_by の gw-01 が offline。第5章 v0.2.1）。
  起動し直すと両方 online に戻る
- 作品04 は CLOCK_SKEW を出さない（v0.2.8 #65）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from iotspec.profile import load_profile

from tests.conftest import Running
from tests.support.app04 import poll
from tests.support.checks import (
    APP,
    GATEWAY,
    MQTT_DEVICE,
    UART_DEVICE,
    acl_denials,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    boot_events,
    events,
    states,
    wait_boot,
    wait_online,
    wait_record,
)
from tests.support.observer import Record, by_kind

START_APP04 = True
DEVICES = (GATEWAY, UART_DEVICE, MQTT_DEVICE)
INGEST_TIMEOUT_S = 30.0
RESTART_TIMEOUT_S = 30.0
LWT_TIMEOUT_S = 10.0  # SIGKILL ではソケットが閉じるので、Mosquitto はすぐに LWT を出す
ZERO_COUNTS = ("duplicates", "schema_invalid", "clock_skew")


def iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


def wire_readings(records: list[Record], device_id: str) -> dict[tuple[str, datetime], float]:
    """線の上の telemetry の (チャネル, エンベロープの ts) → 値。"""
    found: dict[tuple[str, datetime], float] = {}
    for r in by_kind(records, device_id, "telemetry"):
        if r.retain or r.message is None:
            continue
        for reading in r.payload.get("readings") or []:
            found[(str(reading["channel"]), iso(str(r.message["ts"])))] = float(reading["value"])
    return found


def test_latest_readings_match_the_wire(running: Running) -> None:
    for device_id in DEVICES:
        wait_online(running, device_id)
    expected = {(UART_DEVICE, c.channel) for c in load_profile(UART_DEVICE).channels} | {
        (MQTT_DEVICE, c.channel) for c in load_profile(MQTT_DEVICE).channels
    }

    def complete() -> dict[tuple[str, str], dict[str, Any]] | None:
        latest = running.app04.latest()
        return latest if expected <= set(latest) else None

    latest = poll(
        complete, INGEST_TIMEOUT_S, "作品04 の最新値に mcu-c-01 と mcu-cpp-01 の全チャネル"
    )
    checked = {}
    for device_id, channel in sorted(expected):
        item = latest[(device_id, channel)]
        wire = wire_readings(running.observer.records, device_id)
        key = (channel, iso(item["ts"]))
        assert key in wire, (item, sorted(k for k in wire if k[0] == channel)[-3:])
        assert item["value"] == wire[key], (item, wire[key])
        assert item["device_status"] == "online", item
        checked[f"{device_id}/{channel}"] = {"value": item["value"], "ts": item["ts"]}
    running.report["latest"] = checked


def test_boot_events_of_the_other_works(running: Running) -> None:
    wire = {d: wait_boot(running, d) for d in DEVICES}

    def boots() -> dict[str, dict[str, Any]] | None:
        found = {e["device_id"]: e for e in running.app04.events() if e["code"] == "BOOT"}
        return found if set(DEVICES) <= set(found) else None

    stored = poll(boots, INGEST_TIMEOUT_S, "作品04 の /events に3台の BOOT")
    for device_id, record in wire.items():
        assert record.message is not None
        event = stored[device_id]
        assert event["msg_id"] == record.message["msg_id"], (event, record.to_json())
        assert event["detail"] == record.payload.get("detail"), (event, record.to_json())
    running.report["boots"] = {d: stored[d]["detail"] for d in DEVICES}


def test_gateway_kill_makes_it_offline_and_the_bridged_device_unknown(running: Running) -> None:
    for device_id in DEVICES:
        wait_online(running, device_id)
    killed = running.system.stop(GATEWAY, "KILL")
    wait_record(
        running,
        lambda rs: states(after(rs, killed), GATEWAY, "offline"),
        LWT_TIMEOUT_S,
        "gw-01 の LWT（offline）",
    )

    def statuses() -> dict[str, str]:
        return {d: v["status"] for d, v in running.app04.devices().items()}

    down = poll(
        lambda: (
            s
            if (s := statuses()).get(GATEWAY) == "offline" and s.get(UART_DEVICE) == "unknown"
            else None
        ),
        LWT_TIMEOUT_S,
        "作品04 で gw-01 が offline、mcu-c-01 が不明",
    )
    assert down.get(MQTT_DEVICE) == "online", down
    latest = running.app04.latest()
    assert all(
        v["device_status"] == "unknown" for (d, _), v in latest.items() if d == UART_DEVICE
    ), latest
    running.system.start(GATEWAY)
    wait_record(
        running,
        lambda rs: states(after(rs, killed), GATEWAY, "online"),
        RESTART_TIMEOUT_S,
        "gw-01 の online",
    )
    wait_record(
        running,
        lambda rs: states(after(rs, killed), UART_DEVICE, "online"),
        RESTART_TIMEOUT_S,
        "mcu-c-01 の online",
    )
    up = poll(
        lambda: s if all((s := statuses()).get(d) == "online" for d in DEVICES) else None,
        RESTART_TIMEOUT_S,
        "作品04 で3台が online に戻る",
    )
    running.report["gateway_kill"] = {"down": down, "up": up}


def test_counts_and_no_clock_skew_event(running: Running) -> None:
    """/health の重複・Schema 違反・時刻ずれは0。作品04（app-01）は CLOCK_SKEW を MQTT に出さない（v0.2.8 #65）。"""
    health = running.app04.health()
    counts = health["counts"]
    assert all(counts[k] == 0 for k in ZERO_COUNTS), counts
    assert health["db"]["failed_records"] == 0 and health["db"]["duplicate_readings"] == 0, health
    assert not events(running.observer.records, APP, "CLOCK_SKEW")
    assert [e.payload["code"] for e in events(running.observer.records, APP)] == ["BOOT"], [
        e.to_json() for e in events(running.observer.records, APP)
    ]
    assert len(boot_events(running.observer.records, APP)) == 1
    running.report["health_counts"] = counts


def test_common_checks(running: Running) -> None:
    assert_schema_and_topics(running.observer.records)
    assert_no_duplicates_and_increasing(running.observer.records)
    assert not acl_denials(running.system.mosquitto_log())
