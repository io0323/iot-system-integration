"""起動中の3作品と Mosquitto をテストから扱う部品（runner コンテナの中で使う）。

- up()・down()：scripts/up.sh・down.sh を呼ぶ。start()・stop()：scripts/proc.sh で1つだけ起動・停止する
- relay：UART の中継を切る・つなぐ（tests/support/uart_relay.py）。gwctl：作品03 の管理コマンド
- Mosquitto のログ（logs/mosquitto/mosquitto.log）を、この実行で増えた分だけ読む
- 各プロセスのログ（logs/）と、gw-01 の履歴DB（読み取り専用）を読む
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

from tests.support.uart_relay import RelayControl

ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = ROOT / "logs"
MOSQUITTO_LOG = LOG_DIR / "mosquitto" / "mosquitto.log"
RUN_DIR = Path("/tmp/iotsi")
GW_HISTORY = RUN_DIR / "gw" / "history.db"
GW_SOCKET = RUN_DIR / "gw" / "gwctl.sock"
RELAY_SOCKET = RUN_DIR / "uart-relay.sock"
GWCTL = ROOT / "build" / "work03" / "bin" / "gwctl"


class System:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        self._mosquitto_offset = 0
        self.started_mono: float | None = None
        self.up_seconds: float | None = None
        self.env = env or {}
        """up.sh・proc.sh に渡す環境変数（作品01 のシナリオ CSV など。proc.sh の説明）。"""
        self.relay = RelayControl(RELAY_SOCKET)

    # ---- 起動と停止
    def mark_mosquitto_log(self) -> None:
        """ここから後に Mosquitto が書いたログだけを見る。"""
        self._mosquitto_offset = MOSQUITTO_LOG.stat().st_size if MOSQUITTO_LOG.exists() else 0

    def up(self) -> None:
        env = {**os.environ, **self.env, "IOTSI_SKIP_CLEAR_RETAINED": "1"}
        self.started_mono = time.monotonic()
        subprocess.run([str(ROOT / "scripts" / "up.sh")], check=True, env=env, timeout=120)
        self.up_seconds = time.monotonic() - self.started_mono

    def down(self) -> None:
        subprocess.run([str(ROOT / "scripts" / "down.sh")], check=False, timeout=120)

    def start(self, name: str, **env: str) -> float:
        """1つのプロセスを起動する（proc.sh start）。起動を待ち終えた時刻（monotonic）を返す。"""
        merged = {**os.environ, **self.env, **env}
        subprocess.run(
            [str(ROOT / "scripts" / "proc.sh"), "start", name], check=True, env=merged, timeout=60
        )
        return time.monotonic()

    def stop(self, name: str, signal: str = "TERM") -> float:
        """1つのプロセスを止める（proc.sh stop）。シグナルを送る直前の時刻（monotonic）を返す。"""
        sent = time.monotonic()
        subprocess.run(
            [str(ROOT / "scripts" / "proc.sh"), "stop", name, signal], check=True, timeout=60
        )
        return sent

    def signal(self, name: str, signal: str) -> float:
        """1つのプロセスにシグナル（STOP・CONT）を送るだけ（proc.sh signal）。送る直前の時刻（monotonic）を返す。"""
        sent = time.monotonic()
        subprocess.run(
            [str(ROOT / "scripts" / "proc.sh"), "signal", name, signal], check=True, timeout=30
        )
        return sent

    def gwctl(self, *args: str) -> dict[str, Any]:
        """作品03 の gwctl --json（応答は {ok, result|error}）。"""
        done = subprocess.run(
            [str(GWCTL), "--socket", str(GW_SOCKET), "--json", *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert done.stdout.strip(), f"gwctl が何も出さない: {done.stderr}"
        result: dict[str, Any] = json.loads(done.stdout)
        return result

    # ---- ログ
    def mosquitto_log(self) -> list[str]:
        if not MOSQUITTO_LOG.exists():
            return []
        with MOSQUITTO_LOG.open("rb") as f:
            f.seek(self._mosquitto_offset)
            return f.read().decode("utf-8", "replace").splitlines()

    @staticmethod
    def text(name: str) -> str:
        path = LOG_DIR / name
        return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""

    @staticmethod
    def jsonl(name: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for line in System.text(name).splitlines():
            with contextlib.suppress(json.JSONDecodeError):
                value = json.loads(line)
                if isinstance(value, dict):
                    rows.append(value)
        return rows

    # ---- gw-01 の履歴DB（作品03 の内部。読み取り専用で引く）
    @staticmethod
    def gw_history(sql: str, *params: object) -> list[tuple[Any, ...]]:
        if not GW_HISTORY.exists():
            return []
        uri = f"file:{GW_HISTORY}?mode=ro"
        try:
            with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
                return db.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []  # まだ表ができていない・書き込み中
