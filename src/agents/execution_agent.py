from __future__ import annotations

import logging

from src.core.config import AppConfig
from src.core.mt5_connector import MT5Connector
from src.core.types import ExecutionPlan, RiskDecision, TradeSignal
from src.execution.cost_model import CostModel
from src.market.symbol_info import MarketSymbolInfo

logger = logging.getLogger(__name__)


class ExecutionAgent:
    """Plan order execution and estimate costs (Lesson 02 lifecycle: step 3)."""

    def __init__(self, config: AppConfig, connector: MT5Connector, cost_model: CostModel) -> None:
        self.config = config
        self.connector = connector
        self.cost_model = cost_model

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
        if self.config.trading.dry_run:
            logger.info(
                "[DRY RUN] %s %s %.2f lots via %s | %s",
                plan.side.value.upper(),
                plan.symbol,
                plan.lots,
                plan.order_type,
                plan.reason,
            )
            return plan

        raise RuntimeError("Live execution is disabled. Set trading.dry_run=false to enable later.")
