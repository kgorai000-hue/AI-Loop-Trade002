from __future__ import annotations

import math

import numpy as np


def simple_returns(prices: list[float] | np.ndarray) -> np.ndarray:
    arr = np.asarray(prices, dtype=float)
    if len(arr) < 2:
        return np.array([])
    return np.diff(arr) / arr[:-1]


def log_returns(prices: list[float] | np.ndarray) -> np.ndarray:
    arr = np.asarray(prices, dtype=float)
    if len(arr) < 2:
        return np.array([])
    arr = arr[arr > 0]
    if len(arr) < 2:
        return np.array([])
    return np.diff(np.log(arr))


def cumulative_return(returns: np.ndarray, method: str = "log") -> float:
    if len(returns) == 0:
        return 0.0
    if method == "simple":
        return float(np.prod(1.0 + returns) - 1.0)
    return float(np.sum(returns))


def annualize_return(
    total_return: float,
    days: int,
    trading_days_per_year: int = 252,
) -> float:
    if days <= 0:
        return 0.0
    years = days / trading_days_per_year
    if years <= 0:
        return 0.0
    if total_return <= -1.0:
        return -1.0
    return float((1.0 + total_return) ** (1.0 / years) - 1.0)


def annualize_volatility(
    daily_volatility: float,
    trading_days_per_year: int = 252,
) -> float:
    return daily_volatility * math.sqrt(trading_days_per_year)
