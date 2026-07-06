#!/usr/bin/env python3
"""Multi-Agent Trading System entry point (Lesson 21)."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.config import load_config
from src.core.mt5_connector import MT5Connector
from src.data.store import OHLCVStore
from src.system.runner import TradingSystem


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config()
    setup_logging(config.log_level)

    if not config.trading.dry_run and config.project.graduation_stage == "paper":
        print("ERROR: graduation_stage=paper requires trading.dry_run=true")
        return 1

    connector = MT5Connector(config)
    store = OHLCVStore(config.storage.path)
    system = TradingSystem(config, connector, store)

    try:
        connector.connect()
        result = system.run(
            symbols=args.symbol,
            sync_first=args.sync or config.project.sync_before_run,
        )

        print("\n=== Multi-Agent Trading System (Lesson 21) ===")
        print(f"  graduation stage  : {result.integration.graduation_stage}")
        print(f"  data ready          : {result.integration.data_ready}")
        print(f"  pipeline ok         : {result.integration.pipeline_ok}")
        print(f"  ready for paper     : {result.integration.ready_for_paper}")
        print(f"  signals             : {len(result.pipeline.signals)}")
        print(f"  execution plans     : {len(result.pipeline.execution_plans)}")
        print(f"  agents registered   : {len(result.integration.agents)}")

        if result.integration.warnings:
            print("\n  Warnings:")
            for warning in result.integration.warnings[:5]:
                print(f"    - {warning}")

        failed = [c for c in result.integration.pre_live_checklist if not c.passed]
        if failed:
            print(f"\n  Checklist items pending ({len(failed)}):")
            for item in failed[:5]:
                print(f"    [{item.category}] {item.item}: {item.detail}")

        return 0 if result.integration.pipeline_ok else 1
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1
    finally:
        connector.disconnect()


def cmd_sync(args: argparse.Namespace) -> int:
    config = load_config()
    setup_logging(config.log_level)
    connector = MT5Connector(config)
    store = OHLCVStore(config.storage.path)
    system = TradingSystem(config, connector, store)

    try:
        connector.connect()
        stored = system.sync_data(args.symbol)
        print(f"Synced {stored} bars")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1
    finally:
        connector.disconnect()


def cmd_status(args: argparse.Namespace) -> int:
    from src.system.report import print_system_status

    return print_system_status(paper_only=args.paper_only)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Multi-Agent Trading System - modular monolith (Lesson 21)"
    )
    sub = parser.add_subparsers(dest="command")

    run_p = sub.add_parser("run", help="Run full agent pipeline (paper/dry-run)")
    run_p.add_argument("--symbol", action="append", help="Limit to symbols")
    run_p.add_argument("--sync", action="store_true", help="Sync MT5 data before run")
    run_p.set_defaults(func=cmd_run)

    sync_p = sub.add_parser("sync", help="Sync MT5 OHLCV data")
    sync_p.add_argument("--symbol", action="append")
    sync_p.set_defaults(func=cmd_sync)

    status_p = sub.add_parser("status", help="Show architecture and checklist")
    status_p.add_argument("--paper-only", action="store_true")
    status_p.set_defaults(func=cmd_status)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
