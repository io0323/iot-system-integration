"""起動中の3作品と Mosquitto をテストから扱う部品（runner コンテナの中で使う）。

- up()・down()：scripts/up.sh・down.sh を呼ぶ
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

ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = ROOT / "logs"
MOSQUITTO_LOG = LOG_DIR / "mosquitto" / "mosquitto.log"
RUN_DIR = Path("/tmp/iotsi")
GW_HISTORY = RUN_DIR / "gw" / "history.db"


class System:
    def __init__(self) -> None:
        self._mosquitto_offset = 0
        self.started_mono: float | None = None
        self.up_seconds: float | None = None

    # ---- 起動と停止
    def mark_mosquitto_log(self) -> None:
        """ここから後に Mosquitto が書いたログだけを見る。"""
        self._mosquitto_offset = MOSQUITTO_LOG.stat().st_size if MOSQUITTO_LOG.exists() else 0

    def up(self) -> None:
        env = {**os.environ, "IOTSI_SKIP_CLEAR_RETAINED": "1"}
        self.started_mono = time.monotonic()
        subprocess.run([str(ROOT / "scripts" / "up.sh")], check=True, env=env, timeout=120)
        self.up_seconds = time.monotonic() - self.started_mono

    def down(self) -> None:
        subprocess.run([str(ROOT / "scripts" / "down.sh")], check=False, timeout=120)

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
