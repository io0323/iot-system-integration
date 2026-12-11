"""MQTT の観測者：iot/v1/home/# を observer の名義で全部購読し、全メッセージを記録・検証する。

- 届いた順に Record を貯める（受信時刻・トピック・retain・QoS・生のバイト列・JSON・Schema 検証の結果）
- 検証は iotspec.schema.validate（iot-common-spec v0.2.5 の schemas/。spec.md 第1章：Schema が正）
- テストは同期のまま使えるよう、受信は別スレッドのイベントループで動かす
- wait_for() は条件待ち（上限時間つき）。固定の sleep は使わない（CLAUDE.md「運用」）
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from iotspec.schema import validate
from iotspec.sim.mqtt import BrokerAddress, client_for

TOPIC_ROOT = "iot/v1/home/#"
_POLL_S = 0.05


@dataclass
class Record:
    index: int
    received_mono: float
    received_at: str
    topic: str
    retain: bool
    qos: int
    raw: bytes
    message: dict[str, Any] | None
    errors: list[str] = field(default_factory=list)

    # ---- トピックとエンベロープの読み出し（第2・3章）
    @property
    def topic_device(self) -> str:
        return self.topic.split("/")[3] if self.topic.count("/") >= 4 else ""

    @property
    def topic_kind(self) -> str:
        return "/".join(self.topic.split("/")[4:])

    @property
    def schema(self) -> str | None:
        return None if self.message is None else self.message.get("schema")

    @property
    def device_id(self) -> str | None:
        return None if self.message is None else self.message.get("device_id")

    @property
    def payload(self) -> dict[str, Any]:
        if self.message is None:
            return {}
        payload = self.message.get("payload")
        return payload if isinstance(payload, dict) else {}

    def is_kind(self, device_id: str, kind: str) -> bool:
        return (
            self.topic_device == device_id and self.topic_kind == kind and self.message is not None
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "i": self.index,
            "received_at": self.received_at,
            "topic": self.topic,
            "retain": self.retain,
            "qos": self.qos,
            "message": self.message
            if self.message is not None
            else self.raw.decode("utf-8", "replace"),
            "schema_errors": self.errors,
        }


class Observer:
    """observer の名義で全部購読する。start()・stop() で受信を始め・止める。"""

    def __init__(self, broker: BrokerAddress, topic: str = TOPIC_ROOT) -> None:
        self._broker = broker
        self._topic = topic
        self._lock = threading.Lock()
        self._records: list[Record] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._error: BaseException | None = None

    # ---- 起動と停止
    def start(self, timeout: float = 10.0) -> None:
        self._thread = threading.Thread(target=self._run, name="mqtt-observer", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise TimeoutError(f"observer が購読できない（{self._error!r}）")
        if self._error is not None:
            raise RuntimeError("observer が購読できない") from self._error

    def stop(self) -> None:
        if self._loop is not None and self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread is not None:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except BaseException as exc:  # noqa: BLE001  受信スレッドの例外はテスト側で見えるように残す
            self._error = exc
            self._ready.set()

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        async with client_for(self._broker, "observer", unique=True) as client:
            await client.subscribe(self._topic, qos=1)
            self._ready.set()
            reader = asyncio.create_task(self._read(client))
            await self._stop.wait()
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader

    async def _read(self, client: Any) -> None:
        async for message in client.messages:
            raw = bytes(message.payload) if isinstance(message.payload, bytes | bytearray) else b""
            self._add(str(message.topic), bool(message.retain), int(message.qos), raw)

    def _add(self, topic: str, retain: bool, qos: int, raw: bytes) -> None:
        parsed: dict[str, Any] | None
        errors: list[str]
        try:
            value = json.loads(raw)
            parsed = value if isinstance(value, dict) else None
            errors = validate(value) if raw else []
            if parsed is None and raw:
                errors = errors or ["JSON の object ではない"]
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            parsed, errors = None, [] if not raw else [f"JSON として読めない: {exc}"]
        with self._lock:
            self._records.append(
                Record(
                    index=len(self._records),
                    received_mono=time.monotonic(),
                    received_at=datetime.now(UTC).isoformat(timespec="milliseconds"),
                    topic=topic,
                    retain=retain,
                    qos=qos,
                    raw=raw,
                    message=parsed,
                    errors=errors,
                )
            )

    # ---- 読み出し
    @property
    def records(self) -> list[Record]:
        with self._lock:
            return list(self._records)

    def select(self, predicate: Callable[[Record], bool]) -> list[Record]:
        return [r for r in self.records if predicate(r)]

    def wait_for(
        self,
        predicate: Callable[[list[Record]], Any],
        timeout: float,
        what: str,
    ) -> Any:
        """predicate(全記録) が真になる値を返すまで待つ。上限を超えたら AssertionError。"""
        deadline = time.monotonic() + timeout
        while True:
            if self._error is not None:
                raise RuntimeError("observer が止まった") from self._error
            value = predicate(self.records)
            if value:
                return value
            if time.monotonic() >= deadline:
                raise AssertionError(f"{timeout:.0f}秒待っても成り立たない：{what}")
            time.sleep(_POLL_S)

    def dump(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as out:
            for record in self.records:
                out.write(json.dumps(record.to_json(), ensure_ascii=False) + "\n")


def by_kind(records: list[Record], device_id: str, kind: str) -> Iterator[Record]:
    return (r for r in records if r.is_kind(device_id, kind))
