"""基于 SQLite 的纯本地转写与优化历史记录存储。"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..config import get_data_dir


@dataclass
class HistoryRecord:
    id: int
    created_at: float
    source: str
    engine: str
    preset: str
    raw_text: str
    rule_text: str
    final_text: str
    llm_used: bool
    duration_ms: int
    asr_ms: int
    opt_ms: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class HistoryStore:
    """线程安全 SQLite 本地历史库。"""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path if db_path is not None else (get_data_dir() / "history.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    source TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    preset TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    rule_text TEXT NOT NULL,
                    final_text TEXT NOT NULL,
                    llm_used INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    asr_ms INTEGER NOT NULL DEFAULT 0,
                    opt_ms INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_created_at ON history(created_at DESC)"
            )
            self._conn.commit()

    def add(
        self,
        *,
        source: str,
        engine: str,
        preset: str,
        raw_text: str,
        rule_text: str,
        final_text: str,
        llm_used: bool = False,
        duration_ms: int = 0,
        asr_ms: int = 0,
        opt_ms: int = 0,
        created_at: float | None = None,
    ) -> HistoryRecord:
        ts = float(created_at if created_at is not None else time.time())
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO history (
                    created_at, source, engine, preset,
                    raw_text, rule_text, final_text,
                    llm_used, duration_ms, asr_ms, opt_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    source,
                    engine,
                    preset,
                    raw_text,
                    rule_text,
                    final_text,
                    1 if llm_used else 0,
                    max(0, int(duration_ms)),
                    max(0, int(asr_ms)),
                    max(0, int(opt_ms)),
                ),
            )
            self._conn.commit()
            record_id = int(cur.lastrowid)
        return HistoryRecord(
            id=record_id,
            created_at=ts,
            source=source,
            engine=engine,
            preset=preset,
            raw_text=raw_text,
            rule_text=rule_text,
            final_text=final_text,
            llm_used=bool(llm_used),
            duration_ms=max(0, int(duration_ms)),
            asr_ms=max(0, int(asr_ms)),
            opt_ms=max(0, int(opt_ms)),
        )

    def get(self, record_id: int) -> HistoryRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM history WHERE id = ?",
                (int(record_id),),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_recent(self, limit: int = 50, query: str = "") -> list[HistoryRecord]:
        capped = max(1, min(500, int(limit)))
        q = query.strip()
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    """
                    SELECT * FROM history
                    WHERE raw_text LIKE ? OR rule_text LIKE ? OR final_text LIKE ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (like, like, like, capped),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM history
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (capped,),
                ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def delete(self, record_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM history WHERE id = ?", (int(record_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def clear(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM history")
            self._conn.commit()
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> HistoryRecord:
        return HistoryRecord(
            id=int(row["id"]),
            created_at=float(row["created_at"]),
            source=str(row["source"]),
            engine=str(row["engine"]),
            preset=str(row["preset"]),
            raw_text=str(row["raw_text"]),
            rule_text=str(row["rule_text"]),
            final_text=str(row["final_text"]),
            llm_used=bool(row["llm_used"]),
            duration_ms=int(row["duration_ms"]),
            asr_ms=int(row["asr_ms"]),
            opt_ms=int(row["opt_ms"]),
        )
