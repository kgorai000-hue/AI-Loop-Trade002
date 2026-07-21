"""Resident M30 loop: poll new bars, run paper pipeline, weekend review/optimize."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from src.core.config import PROJECT_ROOT, AppConfig
from src.core.mt5_connector import MT5Connector
from src.data.store import OHLCVStore
from src.intelligence.loop import IntelligenceLoop, apply_state_overrides
from src.intelligence.params import LoopParams, params_from_config
from src.intelligence.persistence import StateStore
from src.intelligence.process_lock import ProcessLock
from src.intelligence.validator import ParamValidator
from src.system.runner import TradingSystem

logger = logging.getLogger(__name__)


class ResidentLoopEngine:
    """
    Multi-symbol (up to 12) resident loop for Trade002.

    Each poll cycle:
      1) ensure MT5 connection
      2) optional sync of M30 bars
      3) for each symbol with a new closed bar → paper pipeline (STATE params applied)
      4) on configured weekday/hour → review (degraded metrics → optimize)
    """

    def __init__(
        self,
        config: AppConfig,
        *,
        symbols: list[str] | None = None,
        strategy: str | None = None,
        timeframe: str | None = None,
    ) -> None:
        self.config = config
        self.symbols = list(symbols or config.symbols)
        if len(self.symbols) > config.project.max_symbols:
            raise ValueError(
                f"{len(self.symbols)} symbols exceeds max_symbols={config.project.max_symbols}"
            )
        self.strategy = strategy or config.intelligence.default_strategy
        self.timeframe = (
            timeframe or config.trading.primary_timeframe or "M30"
        ).upper()

        loop_cfg = config.intelligence.loop
        self.poll_seconds = int(loop_cfg.poll_seconds)
        self.review_weekday = int(loop_cfg.review_weekday)
        self.review_hour_utc = int(loop_cfg.review_hour_utc)
        self.sharpe_degrade_trigger = float(loop_cfg.sharpe_degrade_trigger)
        self.run_pipeline_on_bar = bool(loop_cfg.run_pipeline_on_bar)
        self.sync_on_poll = bool(loop_cfg.sync_on_poll)

        self.state_dir = config.intelligence.state_dir
        self.stores = {sym: StateStore(self.state_dir, sym) for sym in self.symbols}
        self._last_review_date: Optional[str] = self._load_last_review_date()

        self.connector = MT5Connector(config)
        self.ohlcv = OHLCVStore(config.storage.path)
        self._lock = ProcessLock.for_project(PROJECT_ROOT, self.state_dir)

    def start(self) -> None:
        self._lock.acquire_or_exit()
        self.connector.connect()
        logger.info(
            "ResidentLoopEngine started symbols=%s tf=%s poll=%ss dry_run=%s",
            self.symbols,
            self.timeframe,
            self.poll_seconds,
            self.config.trading.dry_run,
        )

    def stop(self) -> None:
        try:
            self.connector.disconnect()
        finally:
            self._lock.release()

    def _load_last_review_date(self) -> Optional[str]:
        dates: list[str] = []
        for store in self.stores.values():
            raw = store.read_state().get("last_review_date")
            if isinstance(raw, str) and raw:
                dates.append(raw)
        return max(dates) if dates else None

    def _persist_last_review_date(self, day_key: str) -> None:
        self._last_review_date = day_key
        for store in self.stores.values():
            store.update_state(last_review_date=day_key)

    def should_review(self, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now(timezone.utc)
        if now.weekday() != self.review_weekday:
            return False
        if now.hour < self.review_hour_utc:
            return False
        day_key = now.strftime("%Y-%m-%d")
        persisted = self._load_last_review_date()
        if persisted == day_key or self._last_review_date == day_key:
            return False
        return True

    def ensure_connection(self) -> bool:
        try:
            if not self.connector.is_connected:
                self.connector.connect()
            return True
        except Exception:
            logger.exception("MT5 reconnect failed")
            try:
                self.connector.disconnect()
            except Exception:
                pass
            try:
                self.connector.connect()
                return True
            except Exception:
                logger.exception("MT5 reconnect retry failed")
                return False

    def _latest_bar_time(self, symbol: str) -> Optional[str]:
        bars = self.ohlcv.get_recent_bars(symbol, self.timeframe, 1)
        if not bars:
            return None
        return str(bars[-1].get("time") or "")

    def _process_symbol_bar(self, symbol: str) -> dict[str, Any] | None:
        store = self.stores[symbol]
        latest = self._latest_bar_time(symbol)
        if not latest:
            return None
        last = store.read_state().get("last_processed_bar")
        if last and str(last) >= latest:
            return None

        result: dict[str, Any] = {
            "symbol": symbol,
            "bar_time": latest,
            "pipeline_ok": False,
        }
        if not self.run_pipeline_on_bar:
            store.update_state(last_processed_bar=latest)
            result["skipped"] = "pipeline_disabled"
            return result

        try:
            cfg = apply_state_overrides(self.config, symbol)
            system = TradingSystem(cfg, self.connector, self.ohlcv)
            run = system.run(symbols=[symbol], sync_first=False)
            result["pipeline_ok"] = bool(run.integration.pipeline_ok)
            result["signals"] = len(run.pipeline.signals)
            store.update_state(last_processed_bar=latest)
            logger.info(
                "%s new bar=%s pipeline_ok=%s signals=%s",
                symbol,
                latest,
                result["pipeline_ok"],
                result["signals"],
            )
        except Exception as exc:
            logger.exception("Pipeline failed for %s on bar %s", symbol, latest)
            result["error"] = str(exc)
        return result

    def poll_once(self) -> list[dict[str, Any]]:
        if not self.ensure_connection():
            return []

        if self.sync_on_poll:
            try:
                system = TradingSystem(self.config, self.connector, self.ohlcv)
                synced = system.sync_data(self.symbols)
                logger.debug("Synced %s bars", synced)
            except Exception:
                logger.exception("Sync failed during poll")

        events: list[dict[str, Any]] = []
        for symbol in self.symbols:
            try:
                event = self._process_symbol_bar(symbol)
                if event:
                    events.append(event)
            except Exception:
                logger.exception("poll error for %s", symbol)
        return events

    def metrics_degraded(self, symbol: str) -> bool:
        store = self.stores[symbol]
        last = store.read_state().get("last_metrics") or {}
        prev = last.get("wf_avg_test_sharpe")
        if prev is None:
            prev = last.get("sharpe")
        if prev is None:
            return True

        defaults = params_from_config(self.config)
        working = LoopParams(overrides={**defaults.overrides, **store.get_params().overrides})
        validator = ParamValidator(
            self.config,
            self.ohlcv,
            symbol=symbol,
            strategy=self.strategy,
            timeframe=self.timeframe,
        )
        try:
            fresh = validator.baseline(working)
        except Exception as exc:
            logger.warning("%s fresh baseline failed: %s", symbol, exc)
            return False

        cur = float(fresh.walk_forward_summary.get("avg_test_sharpe", 0.0))
        if abs(float(prev)) > 1e-9:
            deg = max(0.0, (float(prev) - cur) / abs(float(prev)))
            if deg >= self.sharpe_degrade_trigger:
                logger.info(
                    "%s degraded sharpe prev=%.3f cur=%.3f deg=%.2f",
                    symbol,
                    float(prev),
                    cur,
                    deg,
                )
                return True
        if not fresh.quality_gate.passed:
            logger.info("%s quality gate failed on review baseline", symbol)
            return True
        return False

    def review_subloop(self) -> list[dict[str, Any]]:
        outcomes: list[dict[str, Any]] = []
        for symbol in self.symbols:
            logger.info("Review sub-loop starting for %s", symbol)
            try:
                if self.metrics_degraded(symbol):
                    logger.info("%s metrics degraded -> optimizing", symbol)
                    loop = IntelligenceLoop(
                        self.config,
                        self.ohlcv,
                        symbol=symbol,
                        strategy=self.strategy,
                        timeframe=self.timeframe,
                    )
                    outcome = loop.run()
                    outcomes.append(
                        {
                            "symbol": symbol,
                            "ok": True,
                            "optimized": True,
                            "accepted": outcome.accepted,
                            "path": outcome.path,
                            "message": outcome.message,
                            "params": outcome.params,
                            "metrics": outcome.metrics,
                        }
                    )
                else:
                    logger.info("%s metrics stable -> skip optimize", symbol)
                    outcomes.append(
                        {
                            "symbol": symbol,
                            "ok": True,
                            "optimized": False,
                            "skipped": True,
                            "reason": "metrics_stable",
                        }
                    )
            except Exception as exc:
                logger.exception("Review failed for %s", symbol)
                outcomes.append({"symbol": symbol, "ok": False, "error": str(exc)})

        day_key = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._persist_last_review_date(day_key)
        return outcomes

    def run_forever(self) -> None:
        self.start()
        try:
            while True:
                self.poll_once()
                if self.should_review():
                    self.review_subloop()
                time.sleep(self.poll_seconds)
        except KeyboardInterrupt:
            logger.info("ResidentLoopEngine interrupted by user")
        finally:
            self.stop()
