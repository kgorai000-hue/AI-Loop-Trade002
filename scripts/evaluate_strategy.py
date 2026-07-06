from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agents.regime_agent import RegimeAgent
from src.core.config import load_config
from src.data.store import OHLCVStore
from src.features.feature_vector import FeatureEngine
from src.features.indicators import bars_to_arrays
from src.stats.performance import backtest_scores, evaluate_returns


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def compute_score_series(engine: FeatureEngine, bars: list[dict], regime) -> np.ndarray:
    min_bars = engine.config.stats.min_bars
    scores = np.zeros(len(bars))
    for idx in range(min_bars, len(bars)):
        subset = bars[: idx + 1]
        features = engine.build_from_bars("SYM", subset, "TF", regime)
        scores[idx] = features.score if features else 0.0
    return scores


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate feature-based strategy (Lesson 04)")
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--timeframe", help="Override signal timeframe")
    args = parser.parse_args()

    config = load_config()
    setup_logging(config.log_level)
    store = OHLCVStore(config.storage.path)
    engine = FeatureEngine(config)
    regime_agent = RegimeAgent(config, store)

    timeframe = args.timeframe or config.stats.signal_timeframe
    bars = store.get_recent_bars(args.symbol, timeframe, config.history_bars)
    if len(bars) < config.stats.min_bars:
        print(f"ERROR: insufficient bars for {args.symbol}")
        return 1

    regime = regime_agent.assess(args.symbol)
    market_regime = regime.regime if regime else None

    scores = compute_score_series(engine, bars, market_regime)
    _, _, _, closes, _ = bars_to_arrays(bars)
    strategy_returns = backtest_scores(
        closes,
        scores,
        threshold=config.indicators.signal_score_threshold,
    )

    if len(strategy_returns) == 0:
        print("ERROR: could not compute strategy returns")
        return 1

    perf = evaluate_returns(
        strategy_returns,
        risk_free_rate=config.indicators.risk_free_rate,
        periods_per_year=config.trading.trading_days_per_year,
    )

    print(f"\n=== Strategy Evaluation: {args.symbol} ({timeframe}) ===")
    print(f"  regime used       : {market_regime.value if market_regime else 'unknown'}")
    print(f"  score threshold   : {config.indicators.signal_score_threshold}")
    print(f"  total return      : {perf.total_return:.2%}")
    print(f"  annualized return : {perf.annualized_return:.2%}")
    print(f"  Sharpe ratio      : {perf.sharpe_ratio:.2f}")
    print(f"  Sortino ratio     : {perf.sortino_ratio:.2f}")
    print(f"  max drawdown      : {perf.max_drawdown:.2%}")
    print(f"  Calmar ratio      : {perf.calmar_ratio:.2f}")
    print(f"  trades (bars)     : {perf.trades}")
    print(f"  win rate          : {perf.win_rate:.2%}")
    print("\n  Note: simplified backtest for feature evaluation, not live performance.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
