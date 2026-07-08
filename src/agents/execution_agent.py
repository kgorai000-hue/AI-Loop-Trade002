from __future__ import annotations

import logging
import time

from src.core.config import AppConfig
from src.core.mt5_connector import MT5Connector
from src.core.types import ExecutionPlan, RiskDecision, TradeSignal
from src.execution.cost_model import CostModel
from src.execution.exceptions import (
    ApiTimeoutError,
    DataMissingError,
    ExecutionAttempt,
    ExecutionError,
    OrderRejectedError,
)
from src.execution.execution_types import ExecutionLogRecord
from src.execution.order_router import route_order
from src.execution.simulator import ConservativeExecutionSimulator
from src.execution.telemetry import ExecutionTelemetryStore, new_record_id
from src.market.symbol_info import MarketSymbolInfo
from src.market.symbol_registry import SymbolRegistry
from src.trading_log.recorder import TradeLogRecorder

logger = logging.getLogger(__name__)


class ExecutionAgent:
    """Plan and execute orders with conservative simulation and telemetry (Lesson 19)."""

    def __init__(self, config: AppConfig, connector: MT5Connector, cost_model: CostModel) -> None:
        self.config = config
        self.connector = connector
        self.cost_model = cost_model
        self.execution_cfg = config.execution
        self.simulator = ConservativeExecutionSimulator(config)
        self.symbol_registry = SymbolRegistry(config)
        self.telemetry = ExecutionTelemetryStore(self.execution_cfg.telemetry_db_path)
        self.trade_log = TradeLogRecorder(config) if config.trade_log.enabled else None
        self._consecutive_failures = 0
        self._circuit_open = False

    def plan(
        self,
        signal: TradeSignal,
        risk: RiskDecision,
        symbol_info: MarketSymbolInfo,
        daily_volatility: float,
    ) -> ExecutionPlan:
        lots = risk.approved_lots
        routing = route_order(lots, symbol_info, self.execution_cfg)
        cost = self.cost_model.estimate_trade_cost(
            symbol_info=symbol_info,
            lots=lots,
            side=signal.side,
            daily_volatility=daily_volatility,
        )

        expected_price = (
            symbol_info.ask if signal.side.value == "buy" else symbol_info.bid
        )
        canonical = str(self.symbol_registry.to_canonical(signal.symbol))

        return ExecutionPlan(
            symbol=signal.symbol,
            side=signal.side,
            lots=lots,
            order_type=routing.order_type,
            estimated_cost_jpy=cost.total_cost_jpy,
            dry_run=self.config.trading.dry_run,
            expected_price=expected_price,
            child_orders=len(routing.child_lots) or 1,
            algo=routing.algo,
            canonical_symbol=canonical,
            reason=(
                f"{routing.algo} {routing.order_type}; est. cost {cost.total_cost_jpy:.2f} JPY "
                f"({cost.total_cost_pct_of_notional:.4f}% of notional) | {routing.reason}"
            ),
        )

    def execute(
        self,
        plan: ExecutionPlan,
        *,
        symbol_info: MarketSymbolInfo | None = None,
        daily_volatility: float = 0.02,
        child_lots: list[float] | None = None,
        signal: TradeSignal | None = None,
        recent_bars: list[dict] | None = None,
        atr: float = 0.0,
        trace_id: str | None = None,
    ) -> ExecutionPlan:
        if self._circuit_open:
            raise OrderRejectedError(
                "circuit breaker open after repeated execution failures; fail-fast"
            )

        if plan.lots <= 0:
            plan.status = "skipped"
            return plan

        if symbol_info is not None:
            tick_time = getattr(symbol_info, "tick_time", None)
            if tick_time is not None and not self.symbol_registry.validate_quote_age(
                tick_time, self.execution_cfg.quote_max_age_seconds
            ):
                raise DataMissingError(
                    f"stale quote for {plan.symbol}; exceeds {self.execution_cfg.quote_max_age_seconds}s"
                )

        if self.config.trading.dry_run:
            return self._execute_dry_run(
                plan,
                symbol_info,
                daily_volatility,
                child_lots,
                signal=signal,
                recent_bars=recent_bars,
                atr=atr,
                trace_id=trace_id,
            )

        attempts: list[ExecutionAttempt] = []
        last_error: ExecutionError | None = None

        for attempt in range(1, self.execution_cfg.max_retries + 1):
            try:
                result = self._execute_live(plan)
                self._consecutive_failures = 0
                return result
            except ExecutionError as exc:
                last_error = exc
                attempts.append(
                    ExecutionAttempt(
                        attempt=attempt,
                        success=False,
                        message=str(exc),
                        exception_kind=exc.kind,
                    )
                )
                logger.warning(
                    "Execution attempt %d/%d failed (%s): %s",
                    attempt,
                    self.execution_cfg.max_retries,
                    exc.kind.value,
                    exc,
                )
                if attempt < self.execution_cfg.max_retries:
                    time.sleep(self.execution_cfg.retry_backoff_seconds * attempt)

        self._consecutive_failures += 1
        if self._consecutive_failures >= self.execution_cfg.circuit_breaker_threshold:
            self._circuit_open = True
            logger.error("Execution circuit breaker opened after %d failures", self._consecutive_failures)

        if last_error is not None:
            raise last_error
        raise ApiTimeoutError("execution failed without specific error")

    def _execute_dry_run(
        self,
        plan: ExecutionPlan,
        symbol_info: MarketSymbolInfo | None,
        daily_volatility: float,
        child_lots: list[float] | None,
        *,
        signal: TradeSignal | None = None,
        recent_bars: list[dict] | None = None,
        atr: float = 0.0,
        trace_id: str | None = None,
    ) -> ExecutionPlan:
        if not self.execution_cfg.enabled or symbol_info is None:
            logger.info("[DRY RUN] %s %s %.2f lots | %s", plan.side.value.upper(), plan.symbol, plan.lots, plan.reason)
            plan.status = "simulated"
            return plan

        routing = route_order(plan.lots, symbol_info, self.execution_cfg)
        lots_list = child_lots or routing.child_lots or [plan.lots]
        simulated = self.simulator.simulate(
            symbol_info=symbol_info,
            side=plan.side,
            lots=plan.lots,
            child_lots=lots_list,
            daily_volatility=daily_volatility,
            fantasy_price=plan.expected_price,
        )

        plan.average_fill_price = simulated.average_fill_price
        plan.filled_lots = simulated.filled_lots
        plan.latency_ms = simulated.latency_ms
        plan.slippage_pct = simulated.slippage_pct
        plan.fill_ratio = simulated.fill_ratio
        plan.status = simulated.status
        plan.reason = f"[DRY RUN] {simulated.reason}; {plan.reason}"

        if self.execution_cfg.log_executions:
            record_id = new_record_id()
            plan.execution_record_id = self.telemetry.record(
                ExecutionLogRecord(
                    record_id=record_id,
                    timestamp=int(time.time()),
                    symbol=plan.symbol,
                    canonical_symbol=plan.canonical_symbol or plan.symbol,
                    side=plan.side.value,
                    order_type=plan.order_type,
                    expected_price=simulated.expected_price,
                    average_fill_price=simulated.average_fill_price,
                    requested_lots=plan.lots,
                    filled_lots=simulated.filled_lots,
                    slippage_pct=simulated.slippage_pct,
                    latency_ms=simulated.latency_ms,
                    fill_ratio=simulated.fill_ratio,
                    commission_jpy=plan.estimated_cost_jpy,
                    dry_run=True,
                    status=simulated.status,
                    child_orders=plan.child_orders,
                    reason=plan.reason,
                )
            )

        if self.trade_log is not None and symbol_info is not None:
            order_id = self.trade_log.record_execution(
                plan_symbol=plan.symbol,
                plan_side=plan.side.value,
                plan_order_type=plan.order_type,
                plan_lots=plan.lots,
                plan_dry_run=plan.dry_run,
                expected_price=plan.expected_price,
                simulated=simulated,
                symbol_info=symbol_info,
                commission_jpy=plan.estimated_cost_jpy,
                signal=signal,
                trace_id=trace_id,
                recent_bars=recent_bars,
                atr=atr,
            )
            plan.execution_record_id = order_id

        logger.info(
            "[DRY RUN] %s %s req=%.2f fill=%.2f @ %.5f slip=%.3f%% latency=%.0fms | %s",
            plan.side.value.upper(),
            plan.symbol,
            plan.lots,
            plan.filled_lots,
            plan.average_fill_price or 0.0,
            plan.slippage_pct,
            plan.latency_ms,
            plan.status,
        )
        return plan

    def _execute_live(self, plan: ExecutionPlan) -> ExecutionPlan:
        raise RuntimeError("Live execution is disabled. Set trading.dry_run=false to enable later.")

    def summarize_telemetry(self, limit: int = 50):
        return self.telemetry.summarize(limit)

    def summarize_trade_log(self, limit: int = 50):
        if self.trade_log is None:
            return None
        return self.trade_log.store.summarize(limit)
