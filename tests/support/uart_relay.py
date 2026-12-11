"""UART の中継（作品01 ⇔ 作品03）。pty を2つ作り、固定のパス（シンボリックリンク）を両側に渡す。

    python -m tests.support.uart_relay --mcu /tmp/iotsi/uart-mcu --gw /tmp/iotsi/uart-gw \\
        --control /tmp/iotsi/uart-relay.sock --log logs/uart-relay.jsonl

- 両方向にバイトを中継する。「切る」と、その間に届いたバイトは両方向とも捨てる（実機の線が切れたのと同じ）
- どちらかの側が閉じて開き直しても中継は動き続け、相手に EOF を見せない（pty の master を閉じない）。
  閉じている側に向かうバイトは捨てる（電源の入っていない機器に送ったのと同じ）
- 切り替えた時刻と、方向ごとに中継・破棄したバイト数とフレーム数をログ（JSON Lines）に残す。
  フレームは 0x00 で区切って iotspec で復号し、全部中継・全部破棄・一部だけ（partial）を記録する
- フレームの途中で切れてよい（相手は COBS と CRC で立て直す）

socat をやめた理由：作品01 のホスト版は相手が閉じると（read が 0／EIO）終了する（ホスト版の BSP として妥当）。
socat を止めると両側の pty が閉じるので、断を作ると作品01 が終わってしまう（README）。

制御は UNIX ソケットに1行のコマンド（cut・connect・stats）を送り、1行の JSON を受け取る（RelayControl）。
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import select
import signal
import socket
import time
import tty
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from iotspec.uart.frames import Cmd, Discarded, Event, decode_frame

SIDES = ("mcu", "gw")
DIRECTIONS = {"mcu": "mcu_to_gw", "gw": "gw_to_mcu"}  # 読んだ側 → 方向の名前
_POLL_MS = 20


def _now() -> dict[str, Any]:
    return {
        "t": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "mono": round(time.monotonic(), 4),
    }


@dataclass
class Counters:
    relayed_bytes: int = 0
    dropped_bytes: int = 0  # 切っている間に捨てた
    no_peer_bytes: int = 0  # 宛先の側が閉じていて捨てた
    frames: dict[str, int] = field(
        default_factory=lambda: {"relayed": 0, "dropped": 0, "partial": 0}
    )

    def to_json(self) -> dict[str, Any]:
        return {
            "relayed_bytes": self.relayed_bytes,
            "dropped_bytes": self.dropped_bytes,
            "no_peer_bytes": self.no_peer_bytes,
            "frames": dict(self.frames),
        }


@dataclass
class FrameTracker:
    """方向ごとに、元のバイト列を 0x00 で区切り、各バイトが中継されたかを覚えてフレームを分類する。"""

    buffer: bytearray = field(default_factory=bytearray)
    delivered: list[bool] = field(default_factory=list)

    def feed(self, data: bytes, delivered: bool) -> list[tuple[bytes, str]]:
        done: list[tuple[bytes, str]] = []
        for byte in data:
            if byte == 0:
                if self.buffer:
                    flags = [*self.delivered, delivered]  # 区切りの 0x00 も含める
                    status = "relayed" if all(flags) else "dropped" if not any(flags) else "partial"
                    done.append((bytes(self.buffer), status))
                self.buffer.clear()
                self.delivered.clear()
            else:
                self.buffer.append(byte)
                self.delivered.append(delivered)
        return done


def describe(raw: bytes) -> dict[str, Any]:
    frame = decode_frame(raw)
    if isinstance(frame, Discarded):
        return {"type": "DISCARDED", "reason": frame.reason}
    info: dict[str, Any] = {"type": type(frame).__name__.upper(), "seq": frame.seq}
    if isinstance(frame, Cmd):
        info.update(cmd_ref=frame.cmd_ref, op=frame.op, ttl_s=frame.ttl_s)
    elif isinstance(frame, Event):
        info.update(code=frame.code)
    return info


class Side:
    def __init__(self, name: str, link: Path) -> None:
        self.name = name
        self.link = link
        self.master, slave = os.openpty()
        tty.setraw(slave)  # 開く側も raw にするが、最初から raw にしておく（エコーで送り返さない）
        self.slave_name = os.ttyname(slave)
        os.close(slave)  # 自分では slave を持たない：相手が開いているかを master の EIO で知る
        os.set_blocking(self.master, False)
        with contextlib.suppress(FileNotFoundError):
            link.unlink()
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(self.slave_name)
        self.open = False  # 相手（作品のプロセス）が slave を開いているか
        self.pending = bytearray()  # 書ききれなかったバイト（相手が読むのを待つ）

    def close(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self.master)
        with contextlib.suppress(FileNotFoundError):
            if self.link.is_symlink():
                self.link.unlink()


class Relay:
    def __init__(self, mcu: Path, gw: Path, control: Path, log: TextIO) -> None:
        self.sides = {"mcu": Side("mcu", mcu), "gw": Side("gw", gw)}
        self.connected = True
        self.counters = {d: Counters() for d in DIRECTIONS.values()}
        self.trackers = {d: FrameTracker() for d in DIRECTIONS.values()}
        self.log_file = log
        self.running = True
        with contextlib.suppress(FileNotFoundError):
            control.unlink()
        self.control_path = control
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(control))
        self.server.listen(4)
        self.server.setblocking(False)
        self.log("start", mcu=self.sides["mcu"].slave_name, gw=self.sides["gw"].slave_name)

    # ---- ログ
    def log(self, event: str, **fields: Any) -> None:
        self.log_file.write(
            json.dumps({**_now(), "event": event, **fields}, ensure_ascii=False) + "\n"
        )
        self.log_file.flush()

    def snapshot(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "open": {name: side.open for name, side in self.sides.items()},
            "counters": {d: c.to_json() for d, c in self.counters.items()},
        }

    # ---- 中継
    def peer(self, name: str) -> Side:
        return self.sides["gw" if name == "mcu" else "mcu"]

    def set_open(self, side: Side, value: bool) -> None:
        if side.open != value:
            side.open = value
            if not value:
                side.pending.clear()  # 閉じた相手に宛てて溜めていたものは捨てる
            self.log("peer_opened" if value else "peer_closed", side=side.name)

    def pump_read(self, side: Side) -> None:
        while True:
            try:
                data = os.read(side.master, 4096)
            except BlockingIOError:
                self.set_open(side, True)
                return
            except OSError as exc:
                if exc.errno == errno.EIO:  # slave を開いている者がいない
                    self.set_open(side, False)
                    return
                raise
            if not data:
                self.set_open(side, False)
                return
            self.set_open(side, True)
            self.forward(side, data)

    def forward(self, source: Side, data: bytes) -> None:
        direction = DIRECTIONS[source.name]
        counters = self.counters[direction]
        target = self.peer(source.name)
        delivered = False
        if not self.connected:
            counters.dropped_bytes += len(data)
        elif not target.open:
            counters.no_peer_bytes += len(data)
        else:
            target.pending += data
            counters.relayed_bytes += len(data)
            delivered = True
            self.pump_write(target)
        for raw, status in self.trackers[direction].feed(data, delivered):
            counters.frames[status] += 1
            if status != "relayed" or describe(raw)["type"] not in ("HEARTBEAT", "TELEMETRY"):
                # 量の多い HEARTBEAT・TELEMETRY の中継は数えるだけ。破棄と一部だけはすべて記録する
                self.log("frame", dir=direction, status=status, **describe(raw))

    def pump_write(self, side: Side) -> None:
        while side.pending:
            try:
                n = os.write(side.master, side.pending)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno == errno.EIO:
                    self.set_open(side, False)
                    return
                raise
            del side.pending[:n]

    # ---- 制御
    def handle_control(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except BlockingIOError:
                return
            with conn:
                conn.settimeout(2)
                command = conn.recv(256).decode("utf-8", "replace").strip()
                reply: dict[str, Any]
                if command in ("cut", "connect"):
                    want = command == "connect"
                    changed = want != self.connected
                    self.connected = want
                    stamp = _now()
                    if changed:
                        self.log(command, **self.snapshot())
                    reply = {"ok": True, "changed": changed, **stamp, **self.snapshot()}
                elif command == "stats":
                    reply = {"ok": True, **_now(), **self.snapshot()}
                else:
                    reply = {"ok": False, "error": f"知らないコマンド: {command!r}"}
                conn.sendall((json.dumps(reply) + "\n").encode())

    def run(self) -> None:
        poller = select.poll()
        poller.register(self.server, select.POLLIN)
        while self.running:
            fds = {side.master: side for side in self.sides.values()}
            for side in self.sides.values():
                mask = select.POLLIN | (select.POLLOUT if side.pending else 0)
                if side.open:
                    poller.register(side.master, mask)
            try:
                events = poller.poll(_POLL_MS)
            except InterruptedError:
                events = []
            for side in self.sides.values():
                if side.open:
                    poller.unregister(side.master)
            ready = {fd for fd, _ in events}
            if self.server.fileno() in ready:
                self.handle_control()
            for side in fds.values():
                # 閉じている側は poll で HUP が続くので登録せず、毎周回ごとに読んで開き直しを見つける
                if not side.open or side.master in ready:
                    self.pump_read(side)
                if side.open and side.pending:
                    self.pump_write(side)

    def stop(self, *_: Any) -> None:
        self.running = False

    def close(self) -> None:
        self.log("stop", **self.snapshot())
        self.server.close()
        with contextlib.suppress(FileNotFoundError):
            self.control_path.unlink()
        for side in self.sides.values():
            side.close()


class RelayControl:
    """テストから中継を切り替える。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def send(self, command: str) -> dict[str, Any]:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(str(self.path))
            s.sendall(command.encode() + b"\n")
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
        reply: dict[str, Any] = json.loads(data)
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error"))
        return reply

    def cut(self) -> dict[str, Any]:
        return self.send("cut")

    def connect(self) -> dict[str, Any]:
        return self.send("connect")

    def stats(self) -> dict[str, Any]:
        return self.send("stats")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mcu", type=Path, required=True, help="作品01 に渡すパス")
    parser.add_argument("--gw", type=Path, required=True, help="作品03 に渡すパス")
    parser.add_argument("--control", type=Path, required=True, help="制御用の UNIX ソケット")
    parser.add_argument("--log", type=Path, required=True, help="JSON Lines のログ（追記）")
    args = parser.parse_args()
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("a", encoding="utf-8") as log:
        relay = Relay(args.mcu, args.gw, args.control, log)
        signal.signal(signal.SIGTERM, relay.stop)
        signal.signal(signal.SIGINT, relay.stop)
        try:
            relay.run()
        finally:
            relay.close()


if __name__ == "__main__":
    main()
