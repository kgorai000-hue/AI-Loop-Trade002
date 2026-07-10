# MT5 Multi-Agent Trading System

Modular monolith quantitative trading system built from [AI Quantitative Trading: Zero to One](https://waylandz.com/quant-book-ja/) (Lessons 1-22 + Appendices A-B).

Single Python process orchestrating specialized agents: regime detection, signal generation, portfolio construction, risk control, cost estimation, execution simulation, production operations monitoring, and **Appendix A live trade logging** (order → fill → metrics closed loop).

## Course Complete (Lesson 22)

```bash
python scripts/course_summary.py --paper-only
```

Review core insights, misconception checklist, LLM boundaries, and self-check quiz. Future extension stubs (HFT, alt data, distributed agents) live in `src/extensions/` — not wired into the live pipeline.

## Requirements

- Python 3.11+
- MetaTrader 5 terminal (FxPro demo or compatible)
- Windows (MT5 Python API)

```bash
pip install -r requirements.txt
```

## Quick Start

```bash
# 1. Configure broker/symbols in config/settings.yaml (dry_run: true)

# 2. Sync market data from MT5
python main.py sync

# 3. Run full multi-agent pipeline (paper trading)
python main.py run

# 4. Check system status and pre-live checklist
python main.py status
```

## Project Structure

```
main.py                     # Entry point (Lesson 21)
config/settings.yaml        # All parameters
src/
  agents/                   # MetaAgent + specialized agents
  core/data_manager.py      # Unified data access (MT5 OHLCV)
  system/                   # Integration, architecture, lifecycle
  execution/                # Cost models, simulator, telemetry
  trading_log/              # Appendix A: order/fill/metrics persistence
  survival/                 # Appendix B: 12 death modes diagnostic aggregation
  ops/                      # Production monitoring and alerts
  extensions/               # Future stubs (HFT, alt data, distributed) - L22
scripts/                    # Reports and validation tools
tests/                      # Unit and integration tests
```

## Agent Pipeline

```
Data -> Research/Regime -> Signals -> Portfolio -> Evolution
  -> Decision -> CostEstimator -> Risk -> Execution -> Ops
```

All agents communicate via typed dataclasses in one process (modular monolith). Extract to microservices only when scaling requires it.

## Graduation Path (Paper to Live)

| Stage | Config | Action |
|-------|--------|--------|
| Backtest | `graduation_stage: backtest` | Run `scripts/run_backtest_validation.py` |
| Paper | `graduation_stage: paper`, `dry_run: true` | `python main.py run` daily |
| Small Live | `graduation_stage: small_live`, `dry_run: false` | 5-10% capital |
| Scale Up | `graduation_stage: scale_up` | Monthly review |

## Key Scripts

| Script | Purpose |
|--------|---------|
| `main.py run` | Full pipeline |
| `main.py sync` | MT5 data sync |
| `main.py status` | Architecture + checklist |
| `scripts/run_backtest_validation.py` | Backtest quality gate (L7) |
| `scripts/dry_run_pipeline.py` | Detailed pipeline output |
| `scripts/project_report.py` | Lesson 21 report |
| `scripts/course_summary.py` | Lesson 22 course summary |
| `scripts/trade_log_report.py` | Appendix A trade log checklist + summary |
| `scripts/death_modes_report.py` | Appendix B death modes diagnostic + weekly checklist |
| `scripts/run_all_backtest_validation.py` | All symbols x timeframes (M15/M30/H1/H4/D1) |
| `scripts/run_parameter_loop.py` | Loop engineering parameter optimization |
| `scripts/vps/register_scheduled_tasks.ps1` | Register hourly/daily/weekly VPS tasks |

## Future Extensions (Lesson 22.4)

Skeleton only — implement when strategy logic is validated:

| Module | Direction |
|--------|-----------|
| `src/extensions/hft.py` | Order book, latency budgets |
| `src/extensions/alt_data.py` | Alternative data providers |
| `src/extensions/distributed.py` | Agent service extraction criteria |

## Configuration

Edit `config/settings.yaml`. Override secrets locally via `config/settings.local.yaml` (not committed).

Key settings:
- `trading.dry_run` - must be `true` for paper stage
- `project.graduation_stage` - backtest / paper / small_live / scale_up
- `risk.drawdown_*` - 3-tier drawdown control
- `costs.*` - slippage and tradability
- `ops.*` - monitoring thresholds and alerts
- `trade_log.*` - Appendix A SQLite trade log (order/fill/metrics)

## Tests

```bash
python -m pytest tests/ -q
```

## Safety

- Default configuration uses **dry_run mode** (no live orders).
- RiskAgent has veto power and circuit breaker.
- CostEstimator blocks untradable signals (net alpha <= 0).
- OperationsAgent monitors 4 layers and raises alerts.

Do not set `dry_run: false` until pre-live checklist passes (`python main.py status`).
