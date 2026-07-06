from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.config import load_config
from src.data.store import OHLCVStore
from src.features.feature_vector import FeatureEngine
from src.features.indicators import bars_to_arrays, latest_snapshot
from src.stats.performance import evaluate_returns
from src.stats.returns import log_returns
from src.strategies.grid import evaluate_grid
from src.strategies.mean_reversion import evaluate_mean_reversion
from src.strategies.pairs import backtest_pair_returns
from src.strategies.trend_following import evaluate_trend_following


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def backtest_trend(closes: np.ndarray, adx: np.ndarray, cfg) -> np.ndarray:
    returns = log_returns(closes)
    if len(returns) == 0:
        return np.array([])

    strategy = np.zeros(len(returns))
    position = 0.0
    min_bars = cfg.trend_ma_long + 5

    for idx in range(min_bars, len(closes)):
        sig = evaluate_trend_following(
            closes[: idx + 1],
            adx[: idx + 1],
            cfg.trend_ma_short,
            cfg.trend_ma_long,
            cfg.adx_trend_threshold,
        )
        if sig is not None:
            position = 1.0 if sig.side.value == "buy" else -1.0
        strategy[idx - 1] = position * returns[idx - 1]

    return strategy


def backtest_mean_reversion(bars: list[dict], engine: FeatureEngine, cfg) -> np.ndarray:
    _, _, _, closes, _ = bars_to_arrays(bars)
    returns = log_returns(closes)
    if len(returns) == 0:
        return np.array([])

    strategy = np.zeros(len(returns))
    position = 0.0
    min_bars = engine.config.stats.min_bars

    for idx in range(min_bars, len(bars)):
        subset = bars[: idx + 1]
        opens, highs, lows, c, volumes = bars_to_arrays(subset)
        snap = latest_snapshot(
            opens,
            highs,
            lows,
            c,
            volumes,
            **engine._indicator_kwargs(),
        )
        if snap is None:
            continue
        sig = evaluate_mean_reversion(
            snap,
            cfg.mr_rsi_oversold,
            cfg.mr_rsi_overbought,
            cfg.mr_bb_entry_low,
            cfg.mr_bb_entry_high,
        )
        if sig is not None:
            position = 1.0 if sig.side.value == "buy" else -1.0
        strategy[idx - 1] = position * returns[idx - 1]

    return strategy


def backtest_grid(closes: np.ndarray, cfg) -> np.ndarray:
    returns = log_returns(closes)
    if len(returns) == 0:
        return np.array([])

    strategy = np.zeros(len(returns))
    position = 0.0
    lookback = cfg.trend_ma_long

    for idx in range(lookback, len(closes)):
        ref = float(closes[idx - lookback])
        close = float(closes[idx - 1])
        sig = evaluate_grid(
            close,
            ref,
            cfg.grid_step_pct,
            cfg.grid_num_grids,
            cfg.grid_max_loss_pct,
            dry_run_only=True,
        )
        if sig is not None:
            position = 1.0 if sig.side.value == "buy" else -1.0
        strategy[idx - 1] = position * returns[idx - 1]

    return strategy


def print_report(name: str, returns: np.ndarray, risk_free: float, periods: int) -> None:
    if len(returns) == 0:
        print(f"  {name:18} insufficient data")
        return
    perf = evaluate_returns(returns, risk_free, periods)
    print(
        f"  {name:18} ret={perf.total_return:7.2%} sharpe={perf.sharpe_ratio:5.2f} "
        f"mdd={perf.max_drawdown:6.2%} trades={perf.trades:4d}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Backtest classical strategies (Lesson 05, dry-run grid only)"
    )
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--timeframe", help="Override signal timeframe")
    args = parser.parse_args()

    config = load_config()
    setup_logging(config.log_level)
    store = OHLCVStore(config.storage.path)
    engine = FeatureEngine(config)
    cfg = config.strategies

    timeframe = args.timeframe or config.stats.signal_timeframe
    bars = store.get_recent_bars(args.symbol, timeframe, config.history_bars)
    if len(bars) < config.stats.min_bars:
        print(f"ERROR: insufficient bars for {args.symbol}")
        return 1

    _, _, _, closes, _ = bars_to_arrays(bars)
    series = engine.compute_series(bars)
    adx = series["adx"] if series else np.array([])

    trend_ret = backtest_trend(closes, adx, cfg)
    mr_ret = backtest_mean_reversion(bars, engine, cfg)
    grid_ret = backtest_grid(closes, cfg)

    rf = config.indicators.risk_free_rate
    periods = config.trading.trading_days_per_year

    print(f"\n=== Strategy Backtest: {args.symbol} ({timeframe}) ===")
    print("  Note: simplified bar-level backtests for comparison, not live performance.")
    print("  Martingale: NOT implemented (Lesson 5.4 warning only).\n")
    print_report("trend_following", trend_ret, rf, periods)
    print_report("mean_reversion", mr_ret, rf, periods)
    print_report("grid (dry-run)", grid_ret, rf, periods)

    print("\n=== Pairs Backtest ===")
    for pair in cfg.pairs:
        if len(pair) != 2:
            continue
        sym_a, sym_b = pair[0], pair[1]
        bars_a = store.get_recent_bars(sym_a, timeframe, config.history_bars)
        bars_b = store.get_recent_bars(sym_b, timeframe, config.history_bars)
        if len(bars_a) < cfg.pair_lookback + 10 or len(bars_b) < cfg.pair_lookback + 10:
            print(f"  {sym_a}/{sym_b:12} insufficient data")
            continue
        _, _, _, ca, _ = bars_to_arrays(bars_a)
        _, _, _, cb, _ = bars_to_arrays(bars_b)
        pair_ret = backtest_pair_returns(ca, cb, cfg.pair_lookback, cfg.pair_zscore_entry)
        label = f"{sym_a}/{sym_b}"
        print_report(label, pair_ret, rf, periods)

    if len(trend_ret) and len(mr_ret):
        min_len = min(len(trend_ret), len(mr_ret))
        combo = (trend_ret[-min_len:] + mr_ret[-min_len:]) / 2
        print("\n=== Portfolio (50/50 trend + MR proxy) ===")
        print_report("portfolio_proxy", combo, rf, periods)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
