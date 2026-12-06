"""作品04（app-01）の代わり：iotspec のシミュレータの App01 で request を作り、app-01 の名義で発行する。

request/ack は観測者（全購読）が受けるので、ここでは送るだけ。App01 の再送（5秒で応答がなければ）は
シナリオの1回の要求には使わない（テストは1回の request に対する gw-01 の応答だけを見る）。
"""

from __future__ import annotations

import asyncio
from typing import Any

from iotspec.clock import SystemClock
from iotspec.profile import load_profile
from iotspec.sim.devices.app_01 import App01
from iotspec.sim.mqtt import BrokerAddress, client_for


def send_request(broker: BrokerAddress, spec: dict[str, Any]) -> str:
    """spec（kind・target・op・args・lease_s）の request を1回発行し、request_id を返す。"""
    app = App01(load_profile("app-01"), SystemClock(), site="home")
    state = app.request(spec)

    async def publish() -> None:
        async with client_for(broker, "app-01", unique=True) as client:
            for item in app.drain():
                await client.publish(item.topic, item.payload(), qos=item.qos, retain=item.retain)

    asyncio.run(publish())
    return state.request_id
