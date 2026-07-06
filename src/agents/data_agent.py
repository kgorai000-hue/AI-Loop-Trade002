from __future__ import annotations

import logging
from dataclasses import dataclass

from src.core.config import AppConfig
from src.core.mt5_connector import MT5Connector
from src.data.fetcher import FetchResult, OHLCVFetcher
from src.data.store import OHLCVStore

logger = logging.getLogger(__name__)


@dataclass
class SyncSummary:
    results: list[FetchResult]
    total_stored: int
    errors: list[str]


class DataAgent:
    """Data layer agent: fetch OHLCV from MT5 and persist to local storage."""

    def __init__(self, config: AppConfig, connector: MT5Connector, store: OHLCVStore) -> None:
        self.config = config
        self.connector = connector
        self.store = store
        self.fetcher = OHLCVFetcher(connector)

    def sync_all(
        self,
        symbols: list[str] | None = None,
        timeframes: list[str] | None = None,
        history_bars: int | None = None,
    ) -> SyncSummary:
        symbols = symbols or self.config.symbols
        timeframes = timeframes or self.config.timeframes
        history_bars = history_bars or self.config.history_bars

        results: list[FetchResult] = []
        errors: list[str] = []
        total_stored = 0

        for symbol in symbols:
            for timeframe in timeframes:
                try:
                    result = self.sync_symbol(symbol, timeframe, history_bars)
                    results.append(result)
                    total_stored += result.stored
                except Exception as exc:  # noqa: BLE001 - continue other symbols on failure
                    message = f"{symbol} {timeframe}: {exc}"
                    logger.error(message)
                    errors.append(message)

        return SyncSummary(results=results, total_stored=total_stored, errors=errors)

    def sync_symbol(self, symbol: str, timeframe: str, history_bars: int) -> FetchResult:
        resolved = self.connector.ensure_symbol(symbol)
        last_bar_time = self.store.get_last_bar_time(resolved, timeframe)

        bars, mode = self.fetcher.fetch(
            symbol=symbol,
            timeframe=timeframe,
            count=history_bars,
            last_bar_time=last_bar_time,
        )
        stored = self.store.upsert_bars(bars)

        result = FetchResult(
            symbol=resolved,
            timeframe=timeframe,
            fetched=len(bars),
            stored=stored,
            mode=mode,
        )
        logger.info(
            "Synced %s %s [%s]: fetched=%d stored=%d",
            resolved,
            timeframe,
            mode,
            result.fetched,
            result.stored,
        )
        return result
