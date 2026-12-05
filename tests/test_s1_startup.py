"""S1 起動とつながり：作品01〜03 のホスト版を1つの環境で起動し、つながりを確かめる。

期待値の根拠は iot-common-spec v0.2.5（docs/spec.md の節、open-questions の決定番号）。作品の実装から逆算しない。
3作品は1回だけ起動し（conftest の running）、各テストは観測した記録に対して条件待ち（上限つき）で確かめる。
"""

from __future__ import annotations

import json
import secrets
import statistics
import time
from typing import Any

import paho.mqtt.client as paho
import pytest

from iotspec.constants import STALE_PERIOD_MULTIPLIER
from iotspec.profile import load_profile
from iotspec.sim.mqtt import BrokerAddress

from tests.conftest import Running
from tests.support.observer import Record, by_kind

DEVICES = ("gw-01", "mcu-c-01", "mcu-cpp-01")
GATEWAY = "gw-01"
UART_DEVICE = "mcu-c-01"
MQTT_DEVICE = "mcu-cpp-01"

ONLINE_TIMEOUT_S = 30.0
BOOT_TIMEOUT_S = 30.0
HISTORY_TIMEOUT_S = 15.0
ACL_PROBE_TIMEOUT_S = 10.0
# telemetry：どのチャネルも2回以上（間隔が測れる）届くまで待つ。上限は最長の周期の stale の基準＋余裕
TELEMETRY_MIN_ARRIVALS = 2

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
# UART の reset_reason の番号 → 文字列（第7章「値の対応表」、v0.2.2 #38）
UART_RESET_REASON = {
    0: "unknown",
    1: "power_on",
    2: "pin",
    3: "watchdog",
    4: "software",
    5: "brownout",
    6: "low_power",
}
UART_EVENT_BOOT = 1  # 第7章「値の対応表」EVENT code 1 = BOOT


# ---------------------------------------------------------------- 記録の選び方
def live(records: list[Record]) -> list[Record]:
    """この実行で届いたもの（購読時に受けた retain の電文と、retain を消す空の電文を除く）。"""
    return [r for r in records if not r.retain and r.raw]


def online_state(records: list[Record], device_id: str) -> Record | None:
    for r in live(records):
        if r.is_kind(device_id, "state") and r.payload.get("status") == "online":
            return r
    return None


def boot_events(records: list[Record], device_id: str) -> list[Record]:
    return [
        r for r in by_kind(live(records), device_id, "event") if r.payload.get("code") == "BOOT"
    ]


def wait_online(running: Running, device_id: str) -> Record:
    record: Record = running.observer.wait_for(
        lambda rs: online_state(rs, device_id),
        ONLINE_TIMEOUT_S,
        f"{device_id} の state が online になる",
    )
    return record


def wait_boot(running: Running, device_id: str) -> Record:
    found: list[Record] = running.observer.wait_for(
        lambda rs: boot_events(rs, device_id),
        BOOT_TIMEOUT_S,
        f"{device_id} の BOOT event が届く",
    )
    return found[0]


def uart_tx(running: Running, frame_type: str) -> list[dict[str, Any]]:
    """作品01 のログ（--log の JSON Lines）の送信フレーム。"""
    return [
        row
        for row in running.system.jsonl("mcu-c-01.jsonl")
        if row.get("kind") == "tx" and row.get("type") == frame_type
    ]


# ---------------------------------------------------------------- state と bridged_by
@pytest.mark.parametrize("device_id", DEVICES)
def test_state_becomes_online(running: Running, device_id: str) -> None:
    """state が online になる（第3章 state、第2章：retain、発信元の device_id のトピック）。

    bridged_by は作品03 が UART デバイスの代わりに発行する state にだけ付く（第3章、v0.2.1）。
    """
    state = wait_online(running, device_id)
    running.report.setdefault("online_after_up_s", {})[device_id] = round(
        state.received_mono - (running.system.started_mono or state.received_mono), 2
    )
    assert state.device_id == device_id, state.to_json()
    if device_id == UART_DEVICE:
        assert state.payload.get("bridged_by") == GATEWAY, state.to_json()
    else:
        assert "bridged_by" not in state.payload, state.to_json()


@pytest.mark.parametrize("device_id", DEVICES)
def test_state_channels_match_profile(running: Running, device_id: str) -> None:
    """state の channels[] がプロファイルと同じ（第3章、profiles/。mcu-cpp-01 は v0.2.5 #53 の7チャネル）。

    period_ms はプロファイルの値。ただし UART デバイスは STATE フレームの period_ms を優先する（第7章 v0.2.1）。
    """
    state = wait_online(running, device_id)
    profile = load_profile(device_id)
    expected = {c.channel: (c.unit, c.period_ms) for c in profile.channels}
    if device_id == UART_DEVICE:
        frames = uart_tx(running, "STATE")
        assert frames, "作品01 のログに STATE の送信がない"
        period = int(frames[0]["fields"]["period_ms"])
        expected = {ch: (unit, period) for ch, (unit, _) in expected.items()}
    actual = {c["channel"]: (c["unit"], c["period_ms"]) for c in state.payload.get("channels", [])}
    assert actual == expected, state.to_json()
    if device_id == MQTT_DEVICE:
        assert len(actual) == 7


# ---------------------------------------------------------------- BOOT
@pytest.mark.parametrize("device_id", DEVICES)
def test_boot_event_arrives(running: Running, device_id: str) -> None:
    """3台それぞれの BOOT event が届く（第6章：BOOT の発行元は「全て」。v0.2.5 #51 は作品03自身にも当てる）。

    BOOT の boot_id は、同じ起動の online の state の boot_id と同じ（第3章 boot_id）。
    """
    state = wait_online(running, device_id)
    boot = wait_boot(running, device_id)
    assert boot.payload.get("severity") == "info", boot.to_json()
    assert boot.message is not None and state.message is not None
    assert boot.message["boot_id"] == state.message["boot_id"], (boot.to_json(), state.to_json())


def test_mcu_c_01_state_then_boot_order(running: Running) -> None:
    """mcu-c-01 は UART で STATE → BOOT の順に送り（第7章 v0.2.1「STATE待ち」）、MQTT でもその順になる。

    UART の BOOT を変換した detail は {"reset_reason": ...} だけ（第7章 v0.2.2 #38、v0.2.5 #52）。
    reset_reason は UART の BOOT の from を値の対応表で変換したもの。
    """
    boot = wait_boot(running, UART_DEVICE)
    # UART 側（作品01 のログ）：最初の STATE が最初の BOOT より先
    log = [
        row
        for row in running.system.jsonl("mcu-c-01.jsonl")
        if row.get("kind") == "tx" and row.get("type") in ("STATE", "EVENT")
    ]
    first_state = next(i for i, row in enumerate(log) if row["type"] == "STATE")
    uart_boots = [
        (i, row)
        for i, row in enumerate(log)
        if row["type"] == "EVENT" and int(row["fields"]["code"]) == UART_EVENT_BOOT
    ]
    assert uart_boots, "作品01 のログに BOOT の送信がない"
    assert first_state < uart_boots[0][0], log[:5]
    # MQTT 側：同じ boot_id の online の state が BOOT より先に届く
    assert boot.message is not None
    states = [
        r
        for r in by_kind(live(running.observer.records), UART_DEVICE, "state")
        if r.payload.get("status") == "online" and r.message
        and r.message["boot_id"] == boot.message["boot_id"]
    ]
    assert states and states[0].index < boot.index, (boot.to_json(), [s.to_json() for s in states])
    # boot_id は STATE フレームの boot_id（16進8桁、第7章「変換で失わない情報」）
    assert boot.message["boot_id"] == uart_boots_state_boot_id(running)
    # detail は reset_reason だけ。値は UART の BOOT の from の変換
    expected_reason = UART_RESET_REASON[int(uart_boots[0][1]["fields"]["from"])]
    assert boot.payload.get("detail") == {"reset_reason": expected_reason}, boot.to_json()


def uart_boots_state_boot_id(running: Running) -> str:
    frames = uart_tx(running, "STATE")
    assert frames, "作品01 のログに STATE の送信がない"
    return str(frames[0]["fields"]["boot_id"]).lower()


def test_mcu_cpp_01_platform_reason_survives_gateway(running: Running) -> None:
    """mcu-cpp-01 の BOOT の detail.platform_reason（v0.2.5 #52：MQTT で直接送るデバイスは入れてよい）が、
    MQTT で観測でき、gw-01 を経ても落ちない（作品03 は履歴の events.payload に電文の payload を残す）。"""
    boot = wait_boot(running, MQTT_DEVICE)
    detail = boot.payload.get("detail") or {}
    reason = detail.get("platform_reason")
    assert isinstance(reason, str) and reason, boot.to_json()
    running.report["mcu_cpp_01_platform_reason"] = reason
    assert boot.message is not None
    msg_id = boot.message["msg_id"]

    def stored() -> list[dict[str, Any]]:
        rows = running.system.gw_history(
            "SELECT payload FROM events WHERE device_id = ? AND msg_id = ?", MQTT_DEVICE, msg_id
        )
        return [json.loads(r[0]) for r in rows]

    deadline = time.monotonic() + HISTORY_TIMEOUT_S
    rows = stored()
    while not rows and time.monotonic() < deadline:
        time.sleep(0.2)
        rows = stored()
    assert rows, f"gw-01 の履歴に mcu-cpp-01 の BOOT（msg_id {msg_id}）がない"
    assert rows[0].get("detail", {}).get("platform_reason") == reason, rows


# ---------------------------------------------------------------- telemetry の周期
def _arrivals(records: list[Record], device_id: str) -> dict[str, list[float]]:
    """チャネルごとの受信時刻（monotonic）。"""
    times: dict[str, list[float]] = {}
    for r in by_kind(live(records), device_id, "telemetry"):
        for reading in r.payload.get("readings", []):
            if isinstance(reading, dict) and "channel" in reading:
                times.setdefault(str(reading["channel"]), []).append(r.received_mono)
    return times


def test_telemetry_arrives_at_profile_periods(running: Running) -> None:
    """telemetry が各チャネルの周期で届き、stale にならない。

    周期は state の channels[].period_ms（第3章：受信側の stale 判定の基準）。stale は最終更新から
    period_ms の3倍を超えたとき（第5章）。online の state から最初の値まで、値と値の間、最後の値から
    観測の終わりまでのどれも3倍以内であることを確かめる。
    """
    periods: dict[tuple[str, str], int] = {}
    online_at: dict[str, float] = {}
    for device_id in DEVICES:
        state = wait_online(running, device_id)
        online_at[device_id] = state.received_mono
        for c in state.payload.get("channels", []):
            periods[(device_id, c["channel"])] = int(c["period_ms"])
    limit_s = STALE_PERIOD_MULTIPLIER * max(periods.values()) / 1000 + 10

    def enough(records: list[Record]) -> bool:
        arrivals = {d: _arrivals(records, d) for d in DEVICES}
        return all(
            len(arrivals[d].get(ch, [])) >= TELEMETRY_MIN_ARRIVALS for (d, ch) in periods
        )

    running.observer.wait_for(
        enough, limit_s, f"全チャネルの telemetry が{TELEMETRY_MIN_ARRIVALS}回以上届く"
    )
    end = time.monotonic()
    records = running.observer.records
    measured: dict[str, dict[str, Any]] = {}
    stale: list[str] = []
    for device_id in DEVICES:
        arrivals = _arrivals(records, device_id)
        unknown = set(arrivals) - {ch for (d, ch) in periods if d == device_id}
        assert not unknown, f"{device_id} の state にないチャネル：{sorted(unknown)}"
        for (d, channel), period_ms in periods.items():
            if d != device_id:
                continue
            times = arrivals[channel]
            points = [online_at[device_id], *times, end]
            gaps = [b - a for a, b in zip(points, points[1:], strict=False)]
            intervals = [b - a for a, b in zip(times, times[1:], strict=False)]
            measured.setdefault(device_id, {})[channel] = {
                "period_ms": period_ms,
                "count": len(times),
                "median_interval_ms": round(statistics.median(intervals) * 1000),
                "max_gap_ms": round(max(gaps) * 1000),
            }
            if max(gaps) * 1000 > STALE_PERIOD_MULTIPLIER * period_ms:
                stale.append(f"{device_id}/{channel}（最大 {max(gaps) * 1000:.0f}ms、周期 {period_ms}ms）")
    running.report["telemetry"] = measured
    assert not stale, f"stale になったチャネル：{stale}"


def test_gw_01_boot_after_online_once(running: Running) -> None:
    """gw-01 の BOOT は state(online) のあとに1回だけ来る（第6章 BOOT、v0.2.5 #51・#52、open-questions #1）。

    - reset_reason は第6章の7値のどれか。この環境では起動のたびに gw-01 の状態ディレクトリ（履歴DB と、
      作品03 v0.9.3 が置く正常停止の印・前回の OS の boot_id）を空にするので「初回の起動」で、power_on になる
      （io の指示。作品03 の詳細設計 第4章「前回の記録がない → power_on」）
    - platform_reason は空でない文字列（#52。gw-01 は MQTT で直接送るので付けてよい）
    観測の最後まで（telemetry の周期の確認のあと）2回目が来ないことを確かめるため、後の方で流す。
    """
    state = wait_online(running, GATEWAY)
    boot = wait_boot(running, GATEWAY)
    boots = boot_events(running.observer.records, GATEWAY)
    assert len(boots) == 1, [b.to_json() for b in boots]
    assert state.index < boot.index, (state.to_json(), boot.to_json())
    detail = boot.payload.get("detail") or {}
    running.report["gw_01_boot"] = {
        "detail": detail,
        "after_online_ms": round((boot.received_mono - state.received_mono) * 1000),
        "observed_s": round(running.observer.records[-1].received_mono - boot.received_mono, 1),
    }
    assert detail.get("reset_reason") == "power_on", boot.to_json()
    reason = detail.get("platform_reason")
    assert isinstance(reason, str) and reason, boot.to_json()


# ---------------------------------------------------------------- 全メッセージの検査
def test_all_messages_conform_to_schema(running: Running) -> None:
    """観測した全メッセージが Schema に適合する（第1章：Schema が正、第3章 エンベロープ）。

    あわせて、トピックの {device_id} とエンベロープの device_id、トピックの kind と schema が一致する（第2・3章）。
    """
    records = live(running.observer.records)
    assert records, "何も観測していない"
    bad = [r.to_json() for r in records if r.errors or r.message is None]
    assert not bad, json.dumps(bad[:5], ensure_ascii=False, indent=1)
    mismatched = [
        r.to_json()
        for r in records
        if r.device_id != r.topic_device or KIND_OF_SCHEMA.get(r.schema or "") != r.topic_kind
    ]
    assert not mismatched, json.dumps(mismatched[:5], ensure_ascii=False, indent=1)
    running.report["observed_messages"] = len(records)


def _acl_probe(broker: BrokerAddress, client_id: str) -> None:
    """拒否がログに出ることを確かめるための発行。cmd を発行できるのは gw-01 だけ（第8章）なので、
    observer の名義の cmd は拒否される。宛先は存在しないデバイスにする（万一通っても誰も受けない）。
    observer 自身の device_id のトピック（iot/v1/+/observer/telemetry など）は ACL の pattern で許される点に注意。"""
    client = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=client_id)
    user, password = broker.credentials_for("observer")
    client.username_pw_set(user, password)
    client.connect(broker.host, broker.port)
    client.loop_start()
    try:
        info = client.publish("iot/v1/home/iotsi-probe/cmd", b"{}", qos=1)
        info.wait_for_publish(timeout=5)
    finally:
        client.loop_stop()
        client.disconnect()


def test_no_acl_denials(running: Running, broker: BrokerAddress) -> None:
    """ACL 違反（拒否）が Mosquitto のログに無い（第8章「MQTTの認証とACL」）。

    特に gw-01 は UART から変換した mcu-c-01 名義の telemetry・event・state を発行できる。
    検査が空振りしていないことを、わざと拒否される発行（observer の名義）がログに出ることで確かめる。
    """
    for kind in ("state", "event", "telemetry"):
        running.observer.wait_for(
            lambda rs, k=kind: list(by_kind(live(rs), UART_DEVICE, k)),
            BOOT_TIMEOUT_S,
            f"gw-01 が発行した mcu-c-01 の {kind} が届く",
        )
    probe = f"iotsi-acl-probe-{secrets.token_hex(3)}"
    _acl_probe(broker, probe)
    deadline = time.monotonic() + ACL_PROBE_TIMEOUT_S
    while not [line for line in running.system.mosquitto_log() if "Denied" in line and probe in line]:
        assert time.monotonic() < deadline, "わざと拒否させた発行が Mosquitto のログに出ない（検査が効かない）"
        time.sleep(0.1)
    denied = [
        line
        for line in running.system.mosquitto_log()
        if ("Denied" in line or "not authorised" in line.lower()) and probe not in line
    ]
    assert not denied, "\n".join(denied[:20])


def test_no_duplicates_and_seq_increases(running: Running) -> None:
    """(device_id, boot_id, kind, seq) の重複が無く、seq が単調に増える（第3章 seq、第5章 重複）。

    offline の state は seq を進めないので、重複・欠損の判定から外す（第5章、v0.2.1）。
    """
    series: dict[tuple[str, str, str], list[int]] = {}
    for r in live(running.observer.records):
        if r.message is None:
            continue
        kind = KIND_OF_SCHEMA.get(r.schema or "", "")
        if kind == "state" and r.payload.get("status") == "offline":
            continue
        key = (str(r.device_id), str(r.message.get("boot_id")), kind)
        series.setdefault(key, []).append(int(r.message["seq"]))
    assert series
    problems: list[str] = []
    gaps: dict[str, int] = {}
    for key, seqs in sorted(series.items()):
        duplicates = len(seqs) - len(set(seqs))
        if duplicates:
            problems.append(f"{key} の重複 {duplicates} 件")
        not_increasing = [(a, b) for a, b in zip(seqs, seqs[1:], strict=False) if b <= a]
        if not_increasing:
            problems.append(f"{key} で seq が増えていない：{not_increasing[:5]}")
        missing = sum(b - a - 1 for a, b in zip(seqs, seqs[1:], strict=False) if b > a + 1)
        if missing:
            gaps["/".join(key)] = missing
    running.report["seq_series"] = {"/".join(k): len(v) for k, v in sorted(series.items())}
    running.report["seq_gaps"] = gaps
    assert not problems, "\n".join(problems)
