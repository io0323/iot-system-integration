"""本物の作品04（app-01、io0323/iot-env-manager-rpi）をテストから扱う薄い部品（runner コンテナの中で使う）。

- 起動・停止は scripts/proc.sh（start・stop TERM|KILL）。設定とディレクトリは proc.sh の app04_env と $APP04_DIR
- HTTP は作品04 の REST API（/api/v1、作品04 の README「画面と API」・詳細設計 第8章）を httpx で呼ぶ。
  認証は API トークン（operator）。proc.sh が `app04 token create` で作り、/tmp/iotsi/app04/token に置く
- 待ちはすべて条件待ち（上限つき）。固定の sleep は使わない
- 画面の文言を確かめるときは、画面のユーザー（operator、proc.sh が `app04 user create` で作る）でログインして HTML を読む

作品04 と代役（tests/support/app01.py）は、どちらも app-01 の名義で state・event を出すので、同じシナリオの中で
同時に動かさない（代役を使う部分は、作品04 を起動する前か止めたあとに行う）。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx

from tests.support.system import RUN_DIR, System

APP04_DIR = RUN_DIR / "app04"
TOKEN_FILE = APP04_DIR / "token"
PASSWORD_FILE = APP04_DIR / "password"
USER_NAME = "iotsi"
BASE_URL = "http://127.0.0.1:8000"
API = "/api/v1"
NAME = "app-01"
HTTP_TIMEOUT_S = 10.0
POLL_S = 0.1
TERMINAL = ("done", "failed", "rejected")


def poll[T](fetch: Callable[[], T | None], timeout: float, what: str) -> T:
    """fetch() が None でも偽でもない値を返すまで待つ。上限を超えたら AssertionError。"""
    deadline = time.monotonic() + timeout
    while True:
        value = fetch()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(f"{timeout:.0f}秒待っても成り立たない：{what}")
        time.sleep(POLL_S)


def iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


class App04:
    """作品04 の起動・停止と REST API。"""

    def __init__(self, system: System) -> None:
        self.system = system

    # ---- 起動と停止（scripts/proc.sh）
    def start(self) -> float:
        """起動して MQTT につながるまで待つ（proc.sh が /health を見る）。待ち終えた時刻（monotonic）を返す。"""
        return self.system.start(NAME)

    def stop(self, signal: str = "TERM") -> float:
        """止める（TERM は正常停止、KILL は異常終了）。シグナルを送る直前の時刻（monotonic）を返す。"""
        return self.system.stop(NAME, signal)

    # ---- HTTP
    def _client(self) -> httpx.Client:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        return httpx.Client(
            base_url=BASE_URL,
            headers={"Authorization": f"Bearer {token}"},
            timeout=HTTP_TIMEOUT_S,
        )

    def get(self, path: str, **params: Any) -> Any:
        with self._client() as client:
            response = client.get(path, params=params or None)
        assert response.status_code == 200, (path, response.status_code, response.text)
        return response.json()

    def post(self, path: str, body: dict[str, Any], expect: int) -> Any:
        with self._client() as client:
            response = client.post(path, json=body)
        assert response.status_code == expect, (path, response.status_code, response.text)
        return response.json() if response.content else None

    def delete(self, path: str, expect: int) -> Any:
        with self._client() as client:
            response = client.delete(path)
        assert response.status_code == expect, (path, response.status_code, response.text)
        return response.json() if response.content else None

    def health(self) -> dict[str, Any]:
        with httpx.Client(base_url=BASE_URL, timeout=HTTP_TIMEOUT_S) as client:
            response = client.get("/health")
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    # ---- 画面（htmx の部品の HTML。API トークンではなくログインのセッションで読む）
    def page(self, path: str) -> str:
        password = PASSWORD_FILE.read_text(encoding="utf-8").strip()
        with httpx.Client(base_url=BASE_URL, timeout=HTTP_TIMEOUT_S) as client:
            login = client.post("/login", data={"name": USER_NAME, "password": password})
            assert login.status_code == 303, (login.status_code, login.text)
            response = client.get(path)
        # 286 は htmx の「ポーリングを止める」応答（終端になった要求の部品）。本文は 200 と同じく表示される
        assert response.status_code in (200, 286), (path, response.status_code, response.text)
        return response.text

    # ---- 要求（POST /requests、GET /requests/{id}。作品04 詳細設計 第6章）
    def request(
        self, target: str, op: str, args: dict[str, Any] | None = None, lease_s: int | None = None
    ) -> str:
        body: dict[str, Any] = {"target": target, "op": op}
        if args is not None:
            body["args"] = args
        if lease_s is not None:
            body["lease_s"] = lease_s
        accepted = self.post(f"{API}/requests", body, 202)
        return str(accepted["request_id"])

    def get_request(self, request_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.get(f"{API}/requests/{request_id}")
        return result

    def wait_request(self, request_id: str, timeout: float) -> dict[str, Any]:
        """要求が終端（done・failed・rejected）になるまで待つ。"""

        def final() -> dict[str, Any] | None:
            r = self.get_request(request_id)
            return r if r["status"] in TERMINAL else None

        return poll(final, timeout, f"作品04 の要求 {request_id} が終端になる")

    def requests(self) -> list[dict[str, Any]]:
        """要求の履歴（新しい順、最大100件）。"""
        items: list[dict[str, Any]] = self.get(f"{API}/requests")["items"]
        return items

    # ---- 保持（POST・DELETE /holds）
    def start_hold(self, target: str, actuator: str, level: int, until: datetime) -> dict[str, Any]:
        body = {"target": target, "actuator": actuator, "level": level, "until": until.isoformat()}
        started: dict[str, Any] = self.post(f"{API}/holds", body, 201)
        return started

    def hold(self, hold_id: int) -> dict[str, Any]:
        result: dict[str, Any] = self.get(f"{API}/holds/{hold_id}")
        return result

    def release_hold(self, hold_id: int) -> str:
        accepted = self.delete(f"{API}/holds/{hold_id}", 202)
        return str(accepted["request_id"])

    # ---- スケジュール
    def create_schedule(self, definition: dict[str, Any]) -> dict[str, Any]:
        created: dict[str, Any] = self.post(f"{API}/schedules", definition, 201)
        return created

    def delete_schedule(self, schedule_id: int) -> None:
        self.delete(f"{API}/schedules/{schedule_id}", 204)

    def schedule_runs(self, schedule_id: int) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = self.get(f"{API}/schedules/{schedule_id}/runs")["items"]
        return items

    # ---- 参照
    def devices(self) -> dict[str, dict[str, Any]]:
        return {d["device_id"]: d for d in self.get(f"{API}/devices")["items"]}

    def latest(self) -> dict[tuple[str, str], dict[str, Any]]:
        return {
            (r["device_id"], r["channel"]): r for r in self.get(f"{API}/readings/latest")["items"]
        }

    def actuators(self) -> dict[tuple[str, str], dict[str, Any]]:
        return {(a["device_id"], a["actuator"]): a for a in self.get(f"{API}/actuators")["items"]}

    def events(self, **params: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = self.get(f"{API}/events", limit=100, **params)["items"]
        return items
