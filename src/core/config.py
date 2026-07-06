from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_SETTINGS_PATH = CONFIG_DIR / "settings.yaml"
LOCAL_SETTINGS_PATH = CONFIG_DIR / "settings.local.yaml"


@dataclass
class MT5Config:
    path: str | None = None
    login: int | None = None
    password: str | None = None
    server: str | None = None
    timeout_ms: int = 60000


@dataclass
class DataStorageConfig:
    type: str = "sqlite"
    path: str = "data/mt5_loop.db"


@dataclass
class AppConfig:
    broker_name: str
    account_type: str
    mt5: MT5Config
    symbols: list[str]
    default_timeframe: str
    history_bars: int
    timeframes: list[str]
    storage: DataStorageConfig
    log_level: str
    log_file: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = base.copy()
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Invalid YAML structure in {path}")
    return data


def _flatten_symbols(symbols_cfg: dict[str, Any] | list[str]) -> list[str]:
    if isinstance(symbols_cfg, list):
        return symbols_cfg

    ordered: list[str] = []
    for group in ("indices", "commodities", "forex"):
        ordered.extend(symbols_cfg.get(group, []))
    return ordered


def load_config(
    settings_path: Path | None = None,
    local_settings_path: Path | None = None,
) -> AppConfig:
    settings_path = settings_path or DEFAULT_SETTINGS_PATH
    local_settings_path = local_settings_path or LOCAL_SETTINGS_PATH

    if not settings_path.exists():
        raise FileNotFoundError(f"Settings file not found: {settings_path}")

    config_data = _load_yaml(settings_path)
    if local_settings_path.exists():
        config_data = _deep_merge(config_data, _load_yaml(local_settings_path))

    broker_cfg = config_data.get("broker", {})
    mt5_cfg = config_data.get("mt5", {})
    data_cfg = config_data.get("data", {})
    storage_cfg = data_cfg.get("storage", {})
    logging_cfg = config_data.get("logging", {})

    default_timeframe = str(data_cfg.get("default_timeframe", "H1"))
    timeframes = data_cfg.get("timeframes") or [default_timeframe]

    return AppConfig(
        broker_name=broker_cfg.get("name", "unknown"),
        account_type=broker_cfg.get("account_type", "demo"),
        mt5=MT5Config(
            path=mt5_cfg.get("path"),
            login=mt5_cfg.get("login"),
            password=mt5_cfg.get("password"),
            server=mt5_cfg.get("server"),
            timeout_ms=int(mt5_cfg.get("timeout_ms", 60000)),
        ),
        symbols=_flatten_symbols(config_data.get("symbols", {})),
        default_timeframe=default_timeframe,
        history_bars=int(data_cfg.get("history_bars", 500)),
        timeframes=[str(tf) for tf in timeframes],
        storage=DataStorageConfig(
            type=str(storage_cfg.get("type", "sqlite")),
            path=str(storage_cfg.get("path", "data/mt5_loop.db")),
        ),
        log_level=str(logging_cfg.get("level", "INFO")),
        log_file=str(logging_cfg.get("file", "logs/mt5_loop.log")),
        raw=config_data,
    )
