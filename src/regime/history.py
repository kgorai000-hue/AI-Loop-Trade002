from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class RegimeHistoryEntry:
    symbol: str
    timeframe: str
    detected_label: str
    confirmed_label: str
    switched: bool
    reason: str
    timestamp: int


class RegimeHistoryStore:
    """Persist regime decisions for attribution and confirmation (Lesson 12.5)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS regime_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    detected_label TEXT NOT NULL,
                    confirmed_label TEXT NOT NULL,
                    switched INTEGER NOT NULL,
                    reason TEXT,
                    timestamp INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_regime_history_symbol_ts ON regime_history(symbol, timestamp)"
            )

    def last_confirmed_label(self, symbol: str, timeframe: str) -> str | None:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT confirmed_label FROM regime_history
                WHERE symbol = ? AND timeframe = ?
                ORDER BY timestamp DESC LIMIT 1
                """,
                (symbol, timeframe),
            ).fetchone()
        return row[0] if row else None

    def recent_raw_labels(
        self,
        symbol: str,
        timeframe: str,
        limit: int,
    ) -> list[str]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT detected_label FROM regime_history
                WHERE symbol = ? AND timeframe = ?
                ORDER BY timestamp DESC LIMIT ?
                """,
                (symbol, timeframe, limit),
            ).fetchall()
        return [row[0] for row in reversed(rows)]

    def apply_confirmation(self, symbol: str, timeframe: str, detected_label: str, confirm_days: int) -> str:
        """Switch only after N consecutive detections of the same label."""
        if confirm_days <= 1:
            return detected_label

        recent = self.recent_raw_labels(symbol, timeframe, confirm_days - 1)
        if len(recent) < confirm_days - 1:
            last = self.last_confirmed_label(symbol, timeframe)
            return last or detected_label

        if all(label == detected_label for label in recent):
            return detected_label

        last = self.last_confirmed_label(symbol, timeframe)
        return last or detected_label

    def record(
        self,
        symbol: str,
        timeframe: str,
        detected_label: str,
        confirmed_label: str,
        reason: str,
    ) -> RegimeHistoryEntry:
        switched = False
        last = self.last_confirmed_label(symbol, timeframe)
        if last is not None and last != confirmed_label:
            switched = True

        ts = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO regime_history(symbol, timeframe, detected_label, confirmed_label, switched, reason, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (symbol, timeframe, detected_label, confirmed_label, int(switched), reason, ts),
            )

        return RegimeHistoryEntry(
            symbol=symbol,
            timeframe=timeframe,
            detected_label=detected_label,
            confirmed_label=confirmed_label,
            switched=switched,
            reason=reason,
            timestamp=ts,
        )

    def switch_stats(self, symbol: str | None = None, days: int = 365) -> dict[str, float]:
        cutoff = int(time.time()) - days * 86400
        query = """
            SELECT COUNT(*), SUM(switched), MIN(timestamp), MAX(timestamp)
            FROM regime_history WHERE timestamp >= ?
        """
        params: list[object] = [cutoff]
        if symbol:
            query += " AND symbol = ?"
            params.append(symbol)

        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(query, params).fetchone()

        count = int(row[0] or 0)
        switches = int(row[1] or 0)
        if count == 0:
            return {"observations": 0, "switches": 0, "switch_rate": 0.0, "avg_duration_days": 0.0}

        span_days = max(1, (int(row[3]) - int(row[2])) / 86400)
        avg_duration = span_days / max(switches, 1)
        return {
            "observations": float(count),
            "switches": float(switches),
            "switch_rate": switches / count,
            "avg_duration_days": avg_duration,
        }
