"""シナリオに共通の記録の選び方・条件待ち・検査（期待値の根拠は iot-common-spec v0.2.5 の節）。"""

from __future__ import annotations

import itertools
import json
import math
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from iotspec.profile import load_profile

from tests.support.observer import Record, by_kind

if TYPE_CHECKING:
    from tests.conftest import Running

GATEWAY = "gw-01"
UART_DEVICE = "mcu-c-01"
MQTT_DEVICE = "mcu-cpp-01"
APP = "app-01"

ONLINE_TIMEOUT_S = 30.0
BOOT_TIMEOUT_S = 30.0

# エンベロープの schema → トピックの kind（第2・3章）
KIND_OF_SCHEMA = {
    "iot.v1.telemetry": "telemetry",
    "iot.v1.event": "event",
    "iot.v1.state": "state",
    "iot.v1.cmd": "cmd",
    "iot.v1.cmd_ack": "cmd/ack",
    "iot.v1.request": "request",
    "iot.v1.request_ack": "request/ack",
}
# 第7章「値の対応表」
UART_RESET_REASON = {
    0: "unknown",
    1: "power_on",
    2: "pin",
    3: "watchdog",
    4: "software",
    5: "brownout",
    6: "low_power",
}
UART_EVENT_CODE = {
    1: "BOOT",
    2: "STATE_CHANGED",
    3: "THRESHOLD_EXCEEDED",
    4: "THRESHOLD_CLEARED",
    5: "SENSOR_FAULT",
    6: "SENSOR_RECOVERED",
    7: "UPSTREAM_LOST",
    8: "UPSTREAM_RESTORED",
    9: "INTERLOCK_ACTIVE",
    10: "INTERLOCK_RELEASED",
}
UART_SEVERITY = {0: "info", 1: "warning", 2: "critical"}
UART_STATUS = {0: "accepted", 1: "done", 2: "rejected", 3: "failed"}
UART_QUALITY = {0: "good", 1: "stale", 2: "fault"}
UART_EVENT_BOOT = 1
UART_EVENT_UPSTREAM_LOST = 7
UART_EVENT_UPSTREAM_RESTORED = 8
UART_OP_SET_FAN_OVERRIDE = 0x01
UART_OP_GET_DIAG = 0x11
# UART の種別 → 変換先の kind（第7章「seq」：TELEMETRY→telemetry、EVENT→event、STATE→state、ACK→cmd/ack）
UART_KIND = {"TELEMETRY": "telemetry", "EVENT": "event", "STATE": "state", "ACK": "cmd/ack"}
MCU_STATES = load_profile(UART_DEVICE).states  # 0 INIT … 4 SENSOR_FAULT（profiles/mcu-c-01.yaml）


# ---------------------------------------------------------------- 記録の選び方
def live(records: list[Record]) -> list[Record]:
    """この実行で届いたもの（購読時に受けた retain の電文と、retain を消す空の電文を除く）。"""
    return [r for r in records if not r.retain and r.raw]


def states(records: list[Record], device_id: str, status: str | None = None) -> list[Record]:
    return [
        r
        for r in by_kind(live(records), device_id, "state")
        if status is None or r.payload.get("status") == status
    ]


def online_state(records: list[Record], device_id: str) -> Record | None:
    found = states(records, device_id, "online")
    return found[0] if found else None


def events(records: list[Record], device_id: str, code: str | None = None) -> list[Record]:
    return [
        r
        for r in by_kind(live(records), device_id, "event")
        if code is None or r.payload.get("code") == code
    ]


def boot_events(records: list[Record], device_id: str) -> list[Record]:
    return events(records, device_id, "BOOT")


def gw_device_events(records: list[Record], code: str, device_id: str) -> list[Record]:
    """gw-01 が発行した code のイベントのうち、detail.device_id が device_id のもの（作品03 の DEVICE_OFFLINE など）。"""
    return [
        r
        for r in events(records, GATEWAY, code)
        if (r.payload.get("detail") or {}).get("device_id") == device_id
    ]


def request_acks(records: list[Record], request_id: str) -> list[Record]:
    return [
        r
        for r in by_kind(live(records), APP, "request/ack")
        if r.payload.get("request_id") == request_id
    ]


def after(records: list[Record], mono: float) -> list[Record]:
    return [r for r in records if r.received_mono >= mono]


def actuator_levels(
    records: list[Record], device_id: str, actuator: str
) -> list[tuple[Record, int, str | None]]:
    """device_id の telemetry に載った actuator の (記録, level, owner)（第3章 telemetry の actuators[]、v0.2.1）。"""
    found: list[tuple[Record, int, str | None]] = []
    for r in by_kind(live(records), device_id, "telemetry"):
        for a in r.payload.get("actuators") or []:
            if a.get("id") == actuator:
                found.append((r, int(a["level"]), a.get("owner")))
    return found


def cmds_to(records: list[Record], device_id: str, actuator: str | None = None) -> list[Record]:
    """gw-01 が device_id に出した cmd（args.id が actuator のもの）。"""
    return [
        r
        for r in by_kind(live(records), device_id, "cmd")
        if actuator is None or (r.payload.get("args") or {}).get("id") == actuator
    ]


def cmd_acks(records: list[Record], device_id: str, cmd_id: str) -> list[Record]:
    return [
        r for r in by_kind(live(records), device_id, "cmd/ack") if r.payload.get("cmd_id") == cmd_id
    ]


# ---------------------------------------------------------------- 条件待ち
def wait_online(running: Running, device_id: str) -> Record:
    record: Record = running.observer.wait_for(
        lambda rs: online_state(rs, device_id),
        ONLINE_TIMEOUT_S,
        f"{device_id} の state が online になる",
    )
    return record


def wait_boot(running: Running, device_id: str) -> Record:
    found: list[Record] = running.observer.wait_for(
        lambda rs: boot_events(rs, device_id), BOOT_TIMEOUT_S, f"{device_id} の BOOT event が届く"
    )
    return found[0]


def wait_record(
    running: Running, select: Callable[[list[Record]], list[Record]], timeout: float, what: str
) -> Record:
    found: list[Record] = running.observer.wait_for(select, timeout, what)
    return found[0]


def wait_until_mono(running: Running, mono: float, what: str) -> None:
    """観測を続けたまま、指定の時刻（monotonic）まで待つ（観測の窓を閉じるための待ち）。"""
    running.observer.wait_for(
        lambda _rs: time.monotonic() >= mono, mono - time.monotonic() + 5, what
    )


def wait_final_request_ack(running: Running, request_id: str, timeout: float) -> list[Record]:
    """request/ack が最終結果（done・rejected・failed）になるまで待ち、その request_id の ack を全部返す。"""

    def final(rs: list[Record]) -> list[Record]:
        acks = request_acks(rs, request_id)
        return (
            acks
            if any(a.payload.get("status") in ("done", "rejected", "failed") for a in acks)
            else []
        )

    acks: list[Record] = running.observer.wait_for(
        final, timeout, f"request {request_id} の最終結果"
    )
    return acks


# ---------------------------------------------------------------- 作品01 のログ（--log の JSON Lines）
def uart_rows(
    running: Running, log_name: str, kind: str, frame_type: str | None = None
) -> list[dict[str, Any]]:
    return [
        row
        for row in running.system.jsonl(log_name)
        if row.get("kind") == kind and (frame_type is None or row.get("type") == frame_type)
    ]


# ---------------------------------------------------------------- 温度の量子化の幅（作品01 詳細設計 第3章）
# 回路：3.3V → 10kΩ プルアップ → ADC → NTC（10kΩ、B=3435）→ GND。12ビット。生値 = round(4095 × R ÷ (R + 10kΩ))
_R_PULL = 10_000.0
_R25 = 10_000.0
_BETA = 3435.0
_FULL = 4095.0


def _raw(temp_c: float) -> int:
    r = _R25 * math.exp(_BETA * (1.0 / (temp_c + 273.15) - 1.0 / 298.15))
    return math.floor(_FULL * r / (r + _R_PULL) + 0.5)


def _temp_of_raw(raw: float) -> float:
    r = _R_PULL * raw / (_FULL - raw)
    return 1.0 / (math.log(r / _R25) / _BETA + 1.0 / 298.15) - 273.15


def quantization_width(temp_c: float) -> float:
    """temp_c の生値から ±1 LSB 動いたときの温度の差の大きい方＋表現の単位 0.01℃（S2 の決定）。"""
    raw = _raw(temp_c)
    center = _temp_of_raw(raw)
    return max(abs(_temp_of_raw(raw + 1) - center), abs(_temp_of_raw(raw - 1) - center)) + 0.01


# ---------------------------------------------------------------- どのシナリオでも確かめること
def expected_sender(record: Record) -> str:
    """エンベロープの device_id（発信元）の期待値。トピックの {device_id} は telemetry・event・state・cmd/ack・request
    では発信元、cmd・request/ack では宛先で、その発信元は gw-01 だけ（第2章の表、第8章 ACL）。"""
    return GATEWAY if record.topic_kind in ("cmd", "request/ack") else record.topic_device


def assert_schema_and_topics(records: list[Record]) -> int:
    """観測した全メッセージが Schema に適合し、トピックとエンベロープが一致する（第1〜3章）。
    event の detail の必須の形（DATA_DROPPED・DEVICE_OFFLINE・DEVICE_ONLINE・CLOCK_SKEW、v0.2.9 #66）も Schema が確かめる。
    request/ack の done が cmd/ack の limited・applied を写していることも、ここで全シナリオについて確かめる（v0.2.9 #67）。"""
    observed = live(records)
    assert observed, "何も観測していない"
    bad = [r.to_json() for r in observed if r.errors or r.message is None]
    assert not bad, json.dumps(bad[:5], ensure_ascii=False, indent=1)
    mismatched = [
        r.to_json()
        for r in observed
        if r.device_id != expected_sender(r) or KIND_OF_SCHEMA.get(r.schema or "") != r.topic_kind
    ]
    assert not mismatched, json.dumps(mismatched[:5], ensure_ascii=False, indent=1)
    assert_request_acks_copy_cmd_acks(records)
    return len(observed)


RESULT_KEYS = ("limited", "applied")


def assert_request_acks_copy_cmd_acks(records: list[Record]) -> int:
    """request/ack の done の limited・applied は、同じ cmd_id の cmd/ack（done）のものをそのまま写す。cmd/ack に無ければ
    付けない（第3章 request/ack、v0.2.9 #67）。done 以外に付かないことは Schema が確かめる。比べた件数を返す。"""
    compared = 0
    for r in live(records):
        if r.topic_kind != "request/ack" or r.payload.get("status") != "done":
            continue
        cmd_id = r.payload.get("cmd_id")
        source = [
            a.payload
            for a in live(records)
            if a.topic_kind == "cmd/ack"
            and a.payload.get("cmd_id") == cmd_id
            and a.payload.get("status") == "done"
        ]
        assert source, f"done の request/ack に対応する cmd/ack（done）がない：{r.to_json()}"
        expected = {k: source[0][k] for k in RESULT_KEYS if k in source[0]}
        actual = {k: r.payload[k] for k in RESULT_KEYS if k in r.payload}
        assert actual == expected, (r.to_json(), source[0])
        compared += 1
    return compared


def seq_series(records: list[Record]) -> dict[tuple[str, str, str], list[int]]:
    """(device_id, boot_id, kind) ごとの seq（届いた順）。offline の state は seq を進めないので外す（第5章、v0.2.1）。"""
    series: dict[tuple[str, str, str], list[int]] = {}
    for r in live(records):
        if r.message is None:
            continue
        kind = KIND_OF_SCHEMA.get(r.schema or "", "")
        if kind == "state" and r.payload.get("status") == "offline":
            continue
        series.setdefault((str(r.device_id), str(r.message.get("boot_id")), kind), []).append(
            int(r.message["seq"])
        )
    return series


def missing_seqs(seqs: list[int]) -> list[int]:
    return [s for a, b in itertools.pairwise(seqs) for s in range(a + 1, b)]


def assert_no_duplicates_and_increasing(records: list[Record]) -> dict[str, list[int]]:
    """(device_id, boot_id, kind, seq) の重複がなく、seq が単調に増える（第3章 seq、第5章 重複）。欠番を返す。"""
    problems: list[str] = []
    gaps: dict[str, list[int]] = {}
    for key, seqs in sorted(seq_series(records).items()):
        duplicates = len(seqs) - len(set(seqs))
        if duplicates:
            problems.append(f"{key} の重複 {duplicates} 件")
        bad = [(a, b) for a, b in itertools.pairwise(seqs) if b <= a]
        if bad:
            problems.append(f"{key} で seq が増えていない：{bad[:5]}")
        missing = missing_seqs(sorted(set(seqs)))
        if missing:
            gaps["/".join(key)] = missing
    assert not problems, "\n".join(problems)
    return gaps


def acl_denials(lines: list[str], ignore: str | None = None) -> list[str]:
    return [
        line
        for line in lines
        if ("Denied" in line or "not authorised" in line.lower())
        and (ignore is None or ignore not in line)
    ]
