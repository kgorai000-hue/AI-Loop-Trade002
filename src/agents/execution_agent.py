from __future__ import annotations

import logging
import time

from src.core.config import AppConfig
from src.core.mt5_connector import MT5Connector
from src.core.types import ExecutionPlan, RiskDecision, TradeSignal
from src.execution.cost_model import CostModel
from src.execution.exceptions import (
    ApiTimeoutError,
    ExecutionAttempt,
    ExecutionError,
    OrderRejectedError,
)
from src.market.symbol_info import MarketSymbolInfo

logger = logging.getLogger(__name__)


class ExecutionAgent:
    """Plan order execution, estimate costs, handle exceptions (Lesson 02 + 10.5)."""

    def __init__(self, config: AppConfig, connector: MT5Connector, cost_model: CostModel) -> None:
        self.config = config
        self.connector = connector
        self.cost_model = cost_model
        self.execution_cfg = config.execution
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
        cost = self.cost_model.estimate_trade_cost(
            symbol_info=symbol_info,
            lots=lots,
            side=signal.side,
            daily_volatility=daily_volatility,
        )

        order_type = "limit" if symbol_info.spread_points > 50 else "market"
        split_note = ""
        if lots > symbol_info.volume_max * 0.1:
            split_note = " (would split into smaller child orders)"

        return ExecutionPlan(
            symbol=signal.symbol,
            side=signal.side,
            lots=lots,
            order_type=order_type,
            estimated_cost_jpy=cost.total_cost_jpy,
            dry_run=self.config.trading.dry_run,
            reason=(
                f"{order_type} order planned; est. cost {cost.total_cost_jpy:.2f} JPY "
                f"({cost.total_cost_pct_of_notional:.4f}% of notional){split_note}"
            ),
        )

    def execute(self, plan: ExecutionPlan) -> ExecutionPlan:
        if self._circuit_open:
            raise OrderRejectedError(
                "circuit breaker open after repeated execution failures; fail-fast"
            )

        if self.config.trading.dry_run:
            return self._execute_dry_run(plan)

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

    def _execute_dry_run(self, plan: ExecutionPlan) -> ExecutionPlan:
        if plan.lots <= 0:
            logger.info("[DRY RUN] skip zero-lot plan for %s", plan.symbol)
            return plan

        logger.info(
            "[DRY RUN] %s %s %.2f lots via %s | %s",
            plan.side.value.upper(),
            plan.symbol,
            plan.lots,
            plan.order_type,
            plan.reason,
        )
        return plan

    def _execute_live(self, plan: ExecutionPlan) -> ExecutionPlan:
        raise RuntimeError("Live execution is disabled. Set trading.dry_run=false to enable later.")
