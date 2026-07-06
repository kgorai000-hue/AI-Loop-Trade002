from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from src.core.config import DataFetchConfig
from src.core.mt5_connector import MT5Connector
from src.data.fetcher import rates_to_bars
from src.data.store import BarRecord

logger = logging.getLogger(__name__)


@dataclass
class RobustFetchResult:
    bars: list[BarRecord]
    mode: str
    attempts: int


class RobustOHLCVFetcher:
    """MT5 fetch with retry/backoff and empty-data guards (Lesson 6.2)."""

    def __init__(
        self,
        connector: MT5Connector,
        fetch_cfg: DataFetchConfig,
    ) -> None:
        self.connector = connector
        self.fetch_cfg = fetch_cfg

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        count: int,
        last_bar_time: int | None = None,
    ) -> RobustFetchResult:
        cfg = self.fetch_cfg
        last_error: Exception | None = None

        for attempt in range(cfg.max_retries):
            try:
                if not self.connector.is_connected:
                    self.connector.connect()

                if last_bar_time is None:
                    resolved = self.connector.ensure_symbol(symbol)
                    rates = self.connector.get_rates(resolved, timeframe, count)
                    bars = rates_to_bars(resolved, timeframe, rates)
                    mode = "initial"
                else:
                    resolved = self.connector.ensure_symbol(symbol)
                    date_from = datetime.fromtimestamp(last_bar_time, tz=timezone.utc)
                    rates = self.connector.get_rates_from(resolved, timeframe, date_from, count)
                    bars = rates_to_bars(resolved, timeframe, rates)
                    mode = "incremental"

                if not bars:
                    raise RuntimeError(f"Empty data for {symbol} {timeframe}")

                if last_bar_time is None and len(bars) < count * cfg.min_completeness_ratio:
                    logger.warning(
                        "Data incomplete for %s %s: got %d, expected ~%d",
                        symbol,
                        timeframe,
                        len(bars),
                        count,
                    )

                return RobustFetchResult(bars=bars, mode=mode, attempts=attempt + 1)

            except (ConnectionError, RuntimeError, ValueError) as exc:
                last_error = exc
                wait = cfg.backoff_base ** attempt
                logger.warning(
                    "Fetch attempt %d/%d failed for %s %s: %s",
                    attempt + 1,
                    cfg.max_retries,
                    symbol,
                    timeframe,
                    exc,
                )
                if attempt < cfg.max_retries - 1:
                    try:
                        self.connector.disconnect()
                    except Exception:  # noqa: BLE001
                        pass
                    time.sleep(wait)
                continue

        raise RuntimeError(
            f"Fetch failed after {cfg.max_retries} attempts for {symbol} {timeframe}: {last_error}"
        )
