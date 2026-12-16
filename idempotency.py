"""提交幂等存储：Idempotency-Key → 首次响应（SQLite 持久化，24h 过期）。

配合前端/调用方在网络重试时携带同一 `Idempotency-Key`，避免重复创建画布运行或重复扣费。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from utils import ensure_dir

DEFAULT_TTL = 24 * 3600


class IdempotencyStore:
    def __init__(self, db_path: str = "runtime/idempotency.db", ttl: float = DEFAULT_TTL) -> None:
        self._db_path = db_path
        self._ttl = ttl
        self._lock = threading.Lock()
        ensure_dir(Path(db_path).parent)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS idem_keys (
                    key TEXT PRIMARY KEY,
                    response TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def get(self, scope: str, key: str) -> dict | None:
        if not key:
            return None
        full = f"{scope}:{key}"
        with self._lock:
            row = self._conn.execute(
                "SELECT response, created_at FROM idem_keys WHERE key = ?", (full,)
            ).fetchone()
            if row is None:
                return None
            response_json, created_at = row
            if time.time() - created_at > self._ttl:
                self._conn.execute("DELETE FROM idem_keys WHERE key = ?", (full,))
                self._conn.commit()
                return None
            try:
                return json.loads(response_json)
            except json.JSONDecodeError:
                return None

    def set(self, scope: str, key: str, response: dict) -> None:
        if not key:
            return
        full = f"{scope}:{key}"
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO idem_keys (key, response, created_at) VALUES (?, ?, ?)",
                (full, json.dumps(response, ensure_ascii=False), time.time()),
            )
            # 顺手清理过期记录（低频写，开销可控）
            self._conn.execute(
                "DELETE FROM idem_keys WHERE created_at < ?", (time.time() - self._ttl,)
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass


idempotency = IdempotencyStore()
