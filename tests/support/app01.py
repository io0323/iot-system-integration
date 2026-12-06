"""作品04（app-01）の代わり：iotspec のシミュレータの App01 で request を作り、app-01 の名義で発行する。

request/ack は観測者（全購読）が受けるので、ここでは送るだけ。App01 の自動の再送（5秒で応答がなければ）は
使わない。同じ request_id の送り直しは resend_request で明示的に行う（S5）。
"""

from __future__ import annotations

import asyncio
from typing import Any

from iotspec.clock import SystemClock
from iotspec.profile import load_profile
from iotspec.sim.devices.app_01 import App01
from iotspec.sim.mqtt import BrokerAddress, client_for

_SENT: dict[str, tuple[App01, Any]] = {}
"""送った request（request_id → App01 とその状態）。同じ request_id で送り直すために覚えておく。"""


def _publish(broker: BrokerAddress, app: App01) -> None:
    async def publish() -> None:
        async with client_for(broker, "app-01", unique=True) as client:
            for item in app.drain():
                await client.publish(item.topic, item.payload(), qos=item.qos, retain=item.retain)

    asyncio.run(publish())


def send_request(broker: BrokerAddress, spec: dict[str, Any]) -> str:
    """spec（kind・target・op・args・lease_s、schedule なら schedule_id）の request を1回発行し、request_id を返す。"""
    app = App01(load_profile("app-01"), SystemClock(), site="home")
    state = app.request(spec)
    _publish(broker, app)
    _SENT[state.request_id] = (app, state)
    return str(state.request_id)


def resend_request(broker: BrokerAddress, request_id: str) -> None:
    """同じ request_id・同じ payload で送り直す（エンベロープの msg_id・seq・ts は新しい。第4章の再送）。"""
    app, state = _SENT[request_id]
    app._transmit(state)  # App01 の再送と同じ作り方（iotspec.sim.devices.app_01）
    _publish(broker, app)
