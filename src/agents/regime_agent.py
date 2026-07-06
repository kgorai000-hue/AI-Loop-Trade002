from __future__ import annotations

import logging

from src.core.config import AppConfig
from src.core.types import MarketRegime, RegimeAssessment, SignalMode
from src.data.store import OHLCVStore
from src.stats.returns import log_returns
from src.stats.timeseries import detect_regime, regime_to_signal_mode

logger = logging.getLogger(__name__)


class RegimeAgent:
    """Detect market regime and route strategy mode (Lesson 03 Meta Agent prototype)."""

    def __init__(self, config: AppConfig, store: OHLCVStore) -> None:
        self.config = config
        self.store = store
        self.stats = config.stats

    def assess(self, symbol: str, timeframe: str | None = None) -> RegimeAssessment | None:
        timeframe = timeframe or self.stats.analysis_timeframe
        bars = self.store.get_recent_bars(symbol, timeframe, self.config.history_bars)
        if len(bars) < self.stats.min_bars:
            return None

        closes = [float(bar["close"]) for bar in bars]
        returns = log_returns(closes)
        if len(returns) < self.stats.vol_window:
            return None

        regime, ann_vol, recent_return = detect_regime(
            returns,
            vol_crisis=self.stats.regime_vol_crisis,
            vol_bull_max=self.stats.regime_vol_bull_max,
            lookback=self.stats.vol_window,
            trading_days=self.config.trading.trading_days_per_year,
        )
        mode = regime_to_signal_mode(regime)

        reason_map = {
            MarketRegime.CRISIS: f"annual vol {ann_vol:.1%} >= crisis threshold",
            MarketRegime.BULL: f"low vol {ann_vol:.1%} with positive recent return",
            MarketRegime.SIDEWAYS: f"sideways regime (vol {ann_vol:.1%})",
        }

        return RegimeAssessment(
            symbol=symbol,
            regime=regime,
            annualized_volatility=ann_vol,
            recent_return=recent_return,
            recommended_mode=mode,
            reason=reason_map[regime],
        )

    def assess_market_proxy(self) -> RegimeAssessment | None:
        proxy = "#USSPX500"
        if proxy not in self.config.symbols:
            proxy = self.config.symbols[0]
        return self.assess(proxy)
