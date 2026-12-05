"""結合テストの共通の fixture（runner コンテナの中で pytest を動かす。scripts/test.sh）。

running は1モジュール（1シナリオ）で1回だけ3作品を起動する：
  retain の state を消す → 観測者が購読を始める → Mosquitto のログの位置を覚える → scripts/up.sh
終わったら scripts/down.sh で止め、観測した全メッセージを logs/observed-<シナリオ>.jsonl に残す。
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from iotspec.sim.mqtt import BrokerAddress, broker_from_env

from tests.support import retained
from tests.support.observer import Observer
from tests.support.system import LOG_DIR, System


@pytest.fixture(scope="session")
def broker() -> BrokerAddress:
    os.environ.setdefault("IOTSPEC_MQTT_PASSWORD", "iotspec-dev")
    return broker_from_env()


@dataclass
class Running:
    observer: Observer
    system: System
    report: dict[str, Any] = field(default_factory=dict)
    """PR やログに残す計測値（シナリオごとに logs/report-<シナリオ>.json）。"""


@pytest.fixture(scope="module")
def running(request: pytest.FixtureRequest, broker: BrokerAddress) -> Iterator[Running]:
    if os.environ.get("IOTSI_IN_CONTAINER") != "1":
        pytest.fail("runner コンテナの中で動かす（scripts/test.sh）")
    name = request.module.__name__.rsplit(".", 1)[-1].removeprefix("test_")
    asyncio.run(retained.clear())
    observer = Observer(broker)
    observer.start()
    system = System()
    system.mark_mosquitto_log()
    run = Running(observer, system)
    try:
        system.up()
        run.report["up_seconds"] = round(system.up_seconds or 0.0, 2)
        yield run
    finally:
        system.down()
        observer.stop()
        observer.dump(LOG_DIR / f"observed-{name}.jsonl")
        import json

        (LOG_DIR / f"report-{name}.json").write_text(
            json.dumps(run.report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
