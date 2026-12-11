"""UART の中継（tests/support/uart_relay.py）の単体テスト。作品も MQTT も使わない。

中継を別プロセスで起動し、両側の固定パスを自分で開いて確かめる：
中継・切断中の破棄・開き直し（相手に EOF を見せない）・ログ（切り替えの時刻と方向ごとの数）・フレームの分類。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import termios
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from iotspec.uart.frames import Heartbeat, Telemetry, encode_frame

from tests.support.uart_relay import RelayControl

ROOT = Path(__file__).resolve().parents[2]
_TIMEOUT_S = 3.0


@dataclass
class Relay:
    process: subprocess.Popen[bytes]
    mcu: Path
    gw: Path
    log: Path
    control: RelayControl

    def entries(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]


def _wait(cond: Callable[[], Any], what: str, timeout: float = _TIMEOUT_S) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = cond()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"{timeout}秒で成り立たない：{what}")
        time.sleep(0.01)


@pytest.fixture
def relay(tmp_path: Path) -> Iterator[Relay]:
    paths = {name: tmp_path / name for name in ("mcu", "gw", "ctl.sock", "relay.jsonl")}
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "tests.support.uart_relay",
            "--mcu",
            str(paths["mcu"]),
            "--gw",
            str(paths["gw"]),
            "--control",
            str(paths["ctl.sock"]),
            "--log",
            str(paths["relay.jsonl"]),
        ],
        cwd=ROOT,
    )
    _wait(lambda: paths["ctl.sock"].exists(), "中継の起動")
    yield Relay(
        process, paths["mcu"], paths["gw"], paths["relay.jsonl"], RelayControl(paths["ctl.sock"])
    )
    process.terminate()
    process.wait(timeout=5)


def _open(path: Path) -> int:
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    assert not attrs[3] & termios.ECHO, "最初から raw（エコーしない）"
    return fd


def _read_until(fd: int, size: int) -> bytes:
    data = b""

    def more() -> bool:
        nonlocal data
        try:
            data += os.read(fd, 4096)
        except BlockingIOError:
            pass
        return len(data) >= size

    _wait(more, f"{size} バイト届く")
    return data


def _nothing_arrives(fd: int, seconds: float = 0.3) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            data = os.read(fd, 4096)
        except BlockingIOError:
            time.sleep(0.01)
            continue
        raise AssertionError(f"届いてはいけないのに届いた（EOF なら b''）：{data!r}")


def _opened(relay: Relay, side: str) -> None:
    _wait(lambda: relay.control.stats()["open"][side], f"中継が {side} の側の開きを知る")


def test_relays_both_directions(relay: Relay) -> None:
    mcu, gw = _open(relay.mcu), _open(relay.gw)
    _opened(relay, "mcu")
    _opened(relay, "gw")
    os.write(mcu, b"\x01\x02\x00")
    assert _read_until(gw, 3) == b"\x01\x02\x00"
    os.write(gw, b"\x03\x00")
    assert _read_until(mcu, 2) == b"\x03\x00"
    stats = relay.control.stats()["counters"]
    assert stats["mcu_to_gw"]["relayed_bytes"] == 3
    assert stats["gw_to_mcu"]["relayed_bytes"] == 2


def test_cut_drops_both_directions_and_logs_the_switch(relay: Relay) -> None:
    mcu, gw = _open(relay.mcu), _open(relay.gw)
    _opened(relay, "mcu")
    _opened(relay, "gw")
    cut = relay.control.cut()
    assert cut["changed"] and not cut["connected"]
    os.write(mcu, b"\x11" * 10)
    os.write(gw, b"\x22" * 7)
    _wait(
        lambda: (
            relay.control.stats()["counters"]["mcu_to_gw"]["dropped_bytes"] == 10
            and relay.control.stats()["counters"]["gw_to_mcu"]["dropped_bytes"] == 7
        ),
        "切っている間のバイトを両方向とも捨てて数える",
    )
    _nothing_arrives(gw)
    _nothing_arrives(mcu)
    assert relay.control.connect()["changed"]
    os.write(mcu, b"\x33\x00")
    assert _read_until(gw, 2) == b"\x33\x00"  # 切っていた間の 0x11 は来ない
    switches = [e for e in relay.entries() if e["event"] in ("cut", "connect")]
    assert [e["event"] for e in switches] == ["cut", "connect"]
    assert all("t" in e and "mono" in e for e in switches)
    assert switches[1]["counters"]["mcu_to_gw"]["dropped_bytes"] == 10


def test_peer_reopen_does_not_show_eof(relay: Relay) -> None:
    mcu, gw = _open(relay.mcu), _open(relay.gw)
    _opened(relay, "mcu")
    _opened(relay, "gw")
    os.close(mcu)
    _wait(lambda: not relay.control.stats()["open"]["mcu"], "中継が mcu の側の閉じを知る")
    _nothing_arrives(gw)  # gw の側に EOF（b''）が見えない
    os.write(gw, b"\x44" * 5)  # 閉じている mcu に宛てたものは捨てる
    _wait(
        lambda: relay.control.stats()["counters"]["gw_to_mcu"]["no_peer_bytes"] == 5,
        "閉じている側に宛てたバイトを捨てて数える",
    )
    mcu = _open(relay.mcu)
    _opened(relay, "mcu")
    os.write(gw, b"\x55\x00")
    assert _read_until(mcu, 2) == b"\x55\x00"  # 開き直した後は届く。閉じていた間の 0x44 は来ない
    os.write(mcu, b"\x66\x00")
    assert _read_until(gw, 2) == b"\x66\x00"
    events = [e["event"] for e in relay.entries() if e["event"].startswith("peer_")]
    assert "peer_closed" in events and events[-1] == "peer_opened"
    assert relay.process.poll() is None


def test_frames_are_classified_and_cut_mid_frame_is_partial(relay: Relay) -> None:
    mcu, gw = _open(relay.mcu), _open(relay.gw)
    _opened(relay, "mcu")
    _opened(relay, "gw")
    whole = encode_frame(
        Telemetry(seq=1, uptime_ms=1000, temp_c100=2500, quality=0, state=1, fan_pm=0)
    )
    os.write(mcu, whole)
    _read_until(gw, len(whole))
    split = encode_frame(Heartbeat(seq=2, uptime_ms=2000))
    os.write(mcu, split[:4])  # 途中まで中継し、
    _read_until(gw, 4)
    relay.control.cut()
    os.write(mcu, split[4:])  # 残りは切っている間に届く
    _wait(
        lambda: relay.control.stats()["counters"]["mcu_to_gw"]["frames"]["partial"] == 1, "一部だけ"
    )
    relay.control.connect()
    frames = relay.control.stats()["counters"]["mcu_to_gw"]["frames"]
    assert frames == {"relayed": 1, "dropped": 0, "partial": 1}
    partial = [e for e in relay.entries() if e["event"] == "frame" and e["status"] == "partial"]
    assert partial and partial[0]["type"] == "HEARTBEAT" and partial[0]["seq"] == 2
