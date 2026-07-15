from __future__ import annotations

import logging

import numpy as np

from src.core.config import AppConfig
from src.core.types import RegimeAssessment, StrategyKind, TradeSignal
from src.data.store import OHLCVStore
from src.backtest.gate_registry import BACKTEST_STRATEGY_NAMES, GateRegistry
from src.agents.mean_reversion_strategy_agent import MeanReversionStrategyAgent
from src.agents.ml_signal_agent import MLSignalAgent
from src.agents.pair_strategy_agent import PairStrategyAgent
from src.agents.trend_strategy_agent import TrendStrategyAgent
from src.features.indicators import bars_to_arrays
from src.strategies.grid import evaluate_grid

logger = logging.getLogger(__name__)


class PortfolioAgent:
    """Route symbols to classical strategy agents (Lesson 5)."""

    def __init__(self, config: AppConfig, store: OHLCVStore) -> None:
        self.config = config
        self.store = store
        self.trend_agent = TrendStrategyAgent(config, store)
        self.mr_agent = MeanReversionStrategyAgent(config, store)
        self.pair_agent = PairStrategyAgent(config, store)
        self.ml_agent = MLSignalAgent(config, store)
        self._pair_symbols = {
            sym for pair in config.strategies.pairs for sym in pair
        }

    def scan(
        self,
        symbols: list[str] | None = None,
        regime_map: dict[str, RegimeAssessment] | None = None,
        sentiment_map: dict[str, float] | None = None,
        gate_registry: GateRegistry | None = None,
    ) -> list[TradeSignal]:
        symbols = symbols or self.config.symbols
        regime_map = regime_map or {}
        signals: list[TradeSignal] = []

        for symbol in symbols:
            if symbol in self._pair_symbols:
                continue
            regime = regime_map.get(symbol)
            if regime is not None and regime.selected_strategy == StrategyKind.CRISIS_HALT:
                continue

            selected = regime.selected_strategy if regime else StrategyKind.UNCERTAIN
            if selected in (StrategyKind.TREND_FOLLOWING, StrategyKind.UNCERTAIN):
                if self._gate_allows(gate_registry, symbol, "trend_following"):
                    sig = self.trend_agent.generate(symbol, regime)
                    if sig is not None:
                        sig = self._apply_regime_weight(sig, regime, "trend")
                        if sig.strength > 0.05:
                            signals.append(sig)

            if selected in (StrategyKind.MEAN_REVERSION, StrategyKind.UNCERTAIN):
                if self._gate_allows(gate_registry, symbol, "mean_reversion"):
                    sig = self.mr_agent.generate(symbol, regime)
                    if sig is not None:
                        sig = self._apply_regime_weight(sig, regime, "mean_reversion")
                        if sig.strength > 0.05:
                            if not self._duplicate(signals, sig):
                                signals.append(sig)

            grid_sig = self._grid_signal(symbol, regime)
            if grid_sig is not None:
                signals.append(grid_sig)

            if self.config.ml.enabled and self._gate_allows(gate_registry, symbol, "feature_score"):
                ml_sig = self.ml_agent.generate(symbol)
                if ml_sig is not None and not self._duplicate(signals, ml_sig):
                    signals.append(ml_sig)

        pair_signals = self.pair_agent.scan(regime_map)
        for sig in pair_signals:
            if not self._duplicate(signals, sig):
                signals.append(sig)

        if sentiment_map and self.config.llm_research.use_as_feature:
            signals = [self._apply_sentiment_nudge(sig, sentiment_map) for sig in signals]

        return signals

    @staticmethod
    def _gate_allows(gate_registry: GateRegistry | None, symbol: str, strategy: str) -> bool:
        if gate_registry is None:
            return True
        if strategy not in BACKTEST_STRATEGY_NAMES:
            return True
        return gate_registry.check(symbol, strategy)

    def _grid_signal(
        self,
        symbol: str,
        regime: RegimeAssessment | None,
    ) -> TradeSignal | None:
        cfg = self.config.strategies
        if not cfg.grid_dry_run_only:
            return None
        if regime is not None and regime.selected_strategy not in (
            StrategyKind.MEAN_REVERSION,
            StrategyKind.UNCERTAIN,
        ):
            return None

        timeframe = self.config.stats.signal_timeframe
        bars = self.store.get_recent_bars(symbol, timeframe, self.config.history_bars_for(timeframe))
        if len(bars) < cfg.trend_ma_long:
            return None

        _, _, _, closes, _ = bars_to_arrays(bars)
        ref = float(np.mean(closes[-cfg.trend_ma_long:]))
        close = float(closes[-1])
        result = evaluate_grid(
            close,
            ref,
            cfg.grid_step_pct,
            cfg.grid_num_grids,
            cfg.grid_max_loss_pct,
            dry_run_only=cfg.grid_dry_run_only,
        )
        if result is None:
            return None

        from src.core.types import SignalMode

        return TradeSignal(
            symbol=symbol,
            side=result.side,
            timeframe=timeframe,
            strength=result.strength,
            mode=SignalMode.MEAN_REVERSION,
            strategy=StrategyKind.GRID_DRY_RUN,
            predicted_return=result.strength * 0.005,
            confidence=result.strength * 0.5,
            reason=result.reason,
        )

    @staticmethod
    def _duplicate(signals: list[TradeSignal], candidate: TradeSignal) -> bool:
        for sig in signals:
            if sig.symbol == candidate.symbol and sig.side == candidate.side:
                return True
        return False

    def _apply_sentiment_nudge(
        self,
        signal: TradeSignal,
        sentiment_map: dict[str, float],
    ) -> TradeSignal:
        score = sentiment_map.get(signal.symbol)
        if score is None:
            return signal

        cfg = self.config.llm_research
        nudge = score * cfg.sentiment_nudge_strength
        if signal.side.value == "sell":
            nudge = -nudge

        new_strength = max(0.0, min(1.0, signal.strength + nudge))
        return TradeSignal(
            symbol=signal.symbol,
            side=signal.side,
            timeframe=signal.timeframe,
            strength=round(new_strength, 4),
            reason=f"{signal.reason} | sentiment nudge {score:+.2f}",
            mode=signal.mode,
            strategy=signal.strategy,
            predicted_return=signal.predicted_return,
            confidence=signal.confidence,
            requested_lots=signal.requested_lots,
        )

    @staticmethod
    def _apply_regime_weight(
        signal: TradeSignal,
        regime: RegimeAssessment | None,
        weight_key: str,
    ) -> TradeSignal:
        if regime is None or not regime.strategy_weights:
            return signal
        weight = regime.strategy_weights.get(weight_key, 1.0)
        scale = regime.position_scale if regime.position_scale > 0 else 1.0
        factor = min(1.0, weight * scale)
        return TradeSignal(
            symbol=signal.symbol,
            side=signal.side,
            timeframe=signal.timeframe,
            strength=round(signal.strength * factor, 4),
            reason=f"{signal.reason} | regime weight {weight_key}={weight:.0%}",
            mode=signal.mode,
            strategy=signal.strategy,
            predicted_return=signal.predicted_return,
            confidence=(signal.confidence or signal.strength) * factor,
            requested_lots=signal.requested_lots,
        )
