"""retain の state を消す（scripts/up.sh が起動の前に呼ぶ）。

前回の実行の online・offline の state が残っていると、観測者が今回のものと取り違える。
mcu-c-01 の state は gw-01 が代わりに発行するので gw-01 の名義で消す（ACL：第8章）。app-01 は作品04 の state（P5）。
"""

from __future__ import annotations

import asyncio

from iotspec.sim.mqtt import broker_from_env, client_for

DEVICES = ("gw-01", "mcu-c-01", "mcu-cpp-01", "app-01")


async def clear(device_ids: tuple[str, ...] = DEVICES) -> None:
    broker = broker_from_env()
    for device_id in device_ids:
        owner = "gw-01" if device_id == "mcu-c-01" else device_id
        async with client_for(broker, owner, unique=True) as client:
            await client.publish(f"iot/v1/home/{device_id}/state", b"", qos=1, retain=True)


if __name__ == "__main__":
    asyncio.run(clear())
