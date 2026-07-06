from __future__ import annotations

import logging

from src.core.config import AppConfig
from src.core.types import ExecutionPlan, MonitorReport

logger = logging.getLogger(__name__)


class MonitorAgent:
    """Monitor execution quality (Lesson 02 lifecycle: step 4)."""

    def __init__(self, config: AppConfig, slippage_threshold_pct: float = 0.05) -> None:
        self.config = config
        self.slippage_threshold_pct = slippage_threshold_pct

    def review(self, plan: ExecutionPlan) -> MonitorReport:
        if plan.dry_run:
            return MonitorReport(
                symbol=plan.symbol,
                status="simulated",
                message="dry run - no live execution to monitor",
            )

        cost_pct = (plan.estimated_cost_jpy / max(plan.lots, 0.01)) if plan.lots else 0.0
        if cost_pct > self.slippage_threshold_pct:
            return MonitorReport(
                symbol=plan.symbol,
                status="pause",
                message=f"estimated cost {cost_pct:.4f} exceeds threshold {self.slippage_threshold_pct}",
            )

        return MonitorReport(
            symbol=plan.symbol,
            status="ok",
            message="execution quality within threshold",
        )
