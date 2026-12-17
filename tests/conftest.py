"""結合テストの共通の fixture（runner コンテナの中で pytest を動かす。scripts/test.sh）。

running は1モジュール（1シナリオ）で1回だけ3作品を起動する：
  retain の state を消す → 観測者が購読を始める → Mosquitto のログの位置を覚える → scripts/up.sh
終わったら scripts/down.sh で止め、観測した全メッセージを logs/observed-<シナリオ>.jsonl に残す。

モジュールに MCU_C_01_SCENARIO（作品01 のシナリオ CSV の中身。時刻は作品01 の起動からの ms）があれば、
logs/scenario-<シナリオ>.csv に書いて作品01 に --scenario で渡す（P2 決定事項1）。
モジュールの START_APP04 が真なら、作品04（app-01）もいっしょに最初に起動する（scripts/up.sh の IOTSI_START_APP04）。
そうでないシナリオでも、running.app04.start() で途中から起動できる（作品04 の代役と同時には動かさない）。
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from iotspec.sim.mqtt import BrokerAddress, broker_from_env

from tests.support import retained
from tests.support.app04 import App04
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

    @property
    def app04(self) -> App04:
        """本物の作品04（起動・停止と REST API）。"""
        return App04(self.system)


@pytest.fixture(scope="module")
def running(request: pytest.FixtureRequest, broker: BrokerAddress) -> Iterator[Running]:
    if os.environ.get("IOTSI_IN_CONTAINER") != "1":
        pytest.fail("runner コンテナの中で動かす（scripts/test.sh）")
    name = request.module.__name__.rsplit(".", 1)[-1].removeprefix("test_")
    asyncio.run(retained.clear())
    env: dict[str, str] = {}
    scenario = getattr(request.module, "MCU_C_01_SCENARIO", None)
    if scenario:
        csv = LOG_DIR / f"scenario-{name}.csv"
        csv.write_text(scenario, encoding="utf-8")
        env["IOTSI_MCU_C_01_SCENARIO"] = str(csv)
    mcu_cpp_01_args = getattr(request.module, "MCU_CPP_01_ARGS", None)
    if mcu_cpp_01_args:
        env["IOTSI_MCU_CPP_01_ARGS"] = " ".join(mcu_cpp_01_args)
    if getattr(request.module, "START_APP04", False):
        env["IOTSI_START_APP04"] = "1"
    observer = Observer(broker)
    observer.start()
    system = System(env)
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
        (LOG_DIR / f"report-{name}.json").write_text(
            json.dumps(run.report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
