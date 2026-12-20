"""観測者の Schema 検査が、v0.2.9 #66 の event の detail の必須の形を見分けること（作品も MQTT も使わない）。

シナリオは、観測した全 event を assert_schema_and_topics（観測者の Schema 検査）で確かめる。DATA_DROPPED のように
いつも出るとは限らない event もあるので、検査が形の違いを本当に不合格にすることを、ここで確かめておく。
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from iotspec.sim.mqtt import BrokerAddress

from tests.support.observer import Observer

VALID: dict[str, dict[str, Any]] = {
    "DATA_DROPPED": {"source": "inbound", "count": 3},
    "DEVICE_OFFLINE": {"device_id": "mcu-cpp-01"},
    "DEVICE_ONLINE": {"device_id": "mcu-cpp-01"},
}


def errors_of(code: str, detail: Any) -> list[str]:
    message = {
        "schema": "iot.v1.event",
        "msg_id": "01MA9RY9WDJNVTZTE8ZFA9VJHQ",
        "device_id": "gw-01",
        "boot_id": "18768ad3",
        "seq": 1,
        "ts": "2026-12-20T00:00:00.000Z",
        "ts_source": "device",
        "payload": {"code": code, "severity": "warning", "detail": detail},
    }
    observer = Observer(BrokerAddress("localhost", 1883))
    observer._add("iot/v1/home/gw-01/event", False, 1, json.dumps(message).encode())
    return observer.records[0].errors


@pytest.mark.parametrize("code", VALID)
def test_required_detail_passes(code: str) -> None:
    assert errors_of(code, VALID[code]) == []


@pytest.mark.parametrize(
    ("code", "key"), [(code, key) for code, detail in VALID.items() for key in detail]
)
def test_missing_detail_key_is_an_error(code: str, key: str) -> None:
    detail = {k: v for k, v in VALID[code].items() if k != key}
    assert errors_of(code, detail)


@pytest.mark.parametrize("code", VALID)
def test_null_detail_is_an_error(code: str) -> None:
    assert errors_of(code, None)
