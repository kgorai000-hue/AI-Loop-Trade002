from __future__ import annotations

import logging

from src.core.config import AppConfig
from src.core.mt5_connector import MT5Connector
from src.core.types import RiskDecision, RiskDecisionType, TradeSignal, RegimeAssessment
from src.data.store import OHLCVStore
from src.features.feature_vector import FeatureEngine
from src.stats.returns import log_returns
from src.stats.risk import volatility

logger = logging.getLogger(__name__)


class RiskAgent:
    """Risk review with ATR-aware sizing (Lesson 04)."""

    def __init__(self, config: AppConfig, connector: MT5Connector, store: OHLCVStore) -> None:
        self.config = config
        self.connector = connector
        self.store = store
        self.risk = config.risk
        self.stats = config.stats
        self.engine = FeatureEngine(config)

    def review(
        self,
        signal: TradeSignal,
        requested_lots: float,
        regime: RegimeAssessment | None = None,
    ) -> RiskDecision:
        account = self.connector.get_account_info()
        equity = float(account.get("equity", 0.0))
        if equity <= 0:
            return RiskDecision(
                decision=RiskDecisionType.REJECT,
                approved_lots=0.0,
                reason="invalid account equity",
            )

        exposure = self._current_exposure_pct()
        if exposure >= self.risk.max_total_exposure_pct:
            return RiskDecision(
                decision=RiskDecisionType.REJECT,
                approved_lots=0.0,
                reason=f"total exposure {exposure:.1f}% >= max {self.risk.max_total_exposure_pct:.1f}%",
            )

        vol_factor = self._volatility_scale(signal.symbol)
        atr_factor = self._atr_scale(signal.symbol)
        regime_scale = regime.position_scale if regime else 1.0
        scale = min(vol_factor, atr_factor) * regime_scale
        adjusted_lots = round(requested_lots * scale, 2)

        if adjusted_lots <= 0:
            return RiskDecision(
                decision=RiskDecisionType.REJECT,
                approved_lots=0.0,
                reason="position size reduced to zero by risk scaling",
            )

        if adjusted_lots < requested_lots:
            return RiskDecision(
                decision=RiskDecisionType.REDUCE,
                approved_lots=adjusted_lots,
                reason=(
                    f"risk scaling: {requested_lots} -> {adjusted_lots} lots "
                    f"(vol={vol_factor:.2f}, atr={atr_factor:.2f}, regime={regime_scale:.2f})"
                ),
            )

        return RiskDecision(
            decision=RiskDecisionType.APPROVE,
            approved_lots=requested_lots,
            reason="within risk limits",
        )

    def get_atr_stop_distance(self, symbol: str) -> float | None:
        bars = self.store.get_recent_bars(
            symbol,
            self.stats.signal_timeframe,
            self.config.history_bars,
        )
        features = self.engine.build_from_bars(symbol, bars, self.stats.signal_timeframe)
        if features is None:
            return None
        return features.snapshot.atr * self.config.indicators.atr_stop_multiplier

    def _atr_scale(self, symbol: str) -> float:
        bars = self.store.get_recent_bars(symbol, self.stats.signal_timeframe, self.config.history_bars)
        features = self.engine.build_from_bars(symbol, bars, self.stats.signal_timeframe)
        if features is None:
            return 1.0

        atr_pct = features.snapshot.atr_pct
        if atr_pct >= 0.03:
            return 0.25
        if atr_pct >= 0.015:
            return 0.5
        return 1.0

    def _volatility_scale(self, symbol: str) -> float:
        bars = self.store.get_recent_bars(
            symbol,
            self.stats.analysis_timeframe,
            self.config.history_bars,
        )
        if len(bars) < self.stats.vol_window:
            return 1.0

        closes = [float(bar["close"]) for bar in bars]
        returns = log_returns(closes)
        ann_vol = volatility(
            returns[-self.stats.vol_window :],
            annualize=True,
            trading_days=self.config.trading.trading_days_per_year,
        )

        if ann_vol >= self.stats.regime_vol_crisis:
            return 0.25
        if ann_vol >= self.stats.regime_vol_bull_max:
            return 0.5
        return 1.0

    def _current_exposure_pct(self) -> float:
        import MetaTrader5 as mt5

        account = self.connector.get_account_info()
        equity = float(account.get("equity", 0.0))
        margin = float(account.get("margin", 0.0))
        if equity <= 0:
            return 100.0
        if margin > 0:
            return margin / equity * 100.0

        positions = mt5.positions_get()
        if not positions:
            return 0.0

        total_notional = sum(abs(float(p.volume)) for p in positions)
        return min(total_notional * 10.0, 100.0)
