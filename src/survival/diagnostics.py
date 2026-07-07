from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from src.core.config import AppConfig
from src.core.data_manager import DataManager
from src.core.mt5_connector import MT5Connector
from src.data.store import OHLCVStore
from src.extensions.human_intervention import HumanInterventionLog
from src.extensions.regulatory import RegulatoryMonitor
from src.survival.catalog import DEATH_MODE_BY_ID, DIAGNOSTIC_ORDER
from src.survival.types import DeathModeStatus, SurvivalReport, WeeklyCheckItem

if TYPE_CHECKING:
    from src.agents.meta_agent import PipelineResult


@dataclass
class SurvivalContext:
    """Signals gathered from existing modules — no duplicate business logic."""

    mt5_connected: bool = False
    data_valid: bool = True
    data_warnings: list[str] = field(default_factory=list)
    resilience_level: str = "normal"
    resilience_warnings: list[str] = field(default_factory=list)
    avg_slippage_pct: float = 0.0
    avg_fill_ratio: float = 1.0
    slippage_threshold_pct: float = 0.05
    drawdown_pct: float = 0.0
    circuit_breaker_active: bool = False
    risk_circuit_configured: bool = True
    cost_blocked_count: int = 0
    portfolio_leverage: float = 0.0
    max_correlation: float = 0.0
    evolution_drift: bool = False
    decay_stage_count: int = 0
    projected_ic_12m: float | None = None
    ops_healthy: bool = True
    critical_alerts: int = 0
    manual_interventions: int = 0
    regulatory_flags: int = 0
    backtest_gate_configured: bool = True
    execution_enabled: bool = True


class SurvivalDiagnostics:
    """Appendix B: aggregate health from existing Lesson modules (read-only)."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def assess(
        self,
        ctx: SurvivalContext | None = None,
        *,
        connector: MT5Connector | None = None,
        store: OHLCVStore | None = None,
        pipeline: "PipelineResult | None" = None,
    ) -> SurvivalReport:
        ctx = ctx or self.build_context(connector=connector, store=store, pipeline=pipeline)
        modes = [self._evaluate_mode(mode_id, ctx) for mode_id in DIAGNOSTIC_ORDER]
        weekly = self._weekly_checklist(ctx)
        warnings = list(ctx.data_warnings)
        warnings.extend(ctx.resilience_warnings)
        for mode in modes:
            if not mode.healthy:
                warnings.append(f"#{mode.mode_id} {mode.name}: {mode.detail}")
        return SurvivalReport(modes=modes, weekly_checklist=weekly, warnings=warnings)

    def build_context(
        self,
        *,
        connector: MT5Connector | None = None,
        store: OHLCVStore | None = None,
        pipeline: "PipelineResult | None" = None,
    ) -> SurvivalContext:
        ctx = SurvivalContext(
            slippage_threshold_pct=self.config.execution.slippage_threshold_pct,
            risk_circuit_configured=self.config.risk.drawdown_circuit_pct > 0,
            backtest_gate_configured=self.config.project.min_backtest_sharpe > 0,
            execution_enabled=self.config.execution.enabled,
        )

        if connector is not None:
            ctx.mt5_connected = connector.is_connected

        if store is not None:
            dm = DataManager(self.config, store)
            symbols = self.config.symbols[:3]
            all_valid = True
            for symbol in symbols:
                valid, errors = dm.validate(symbol)
                if not valid:
                    all_valid = False
                    ctx.data_warnings.extend(f"{symbol}: {e}" for e in errors[:2])
            ctx.data_valid = all_valid

        intervention_log = HumanInterventionLog(self.config.ops.structured_log_dir)
        ctx.manual_interventions = intervention_log.recent_count(days=7)

        regulatory = RegulatoryMonitor()
        ctx.regulatory_flags = len(regulatory.active_flags())

        if pipeline is not None:
            self._enrich_from_pipeline(ctx, pipeline)

        return ctx

    def _enrich_from_pipeline(self, ctx: SurvivalContext, pipeline: "PipelineResult") -> None:
        if pipeline.resilience_report:
            rep = pipeline.resilience_report
            ctx.resilience_level = rep.level_name
            ctx.resilience_warnings = list(rep.warnings)
            ctx.data_valid = ctx.data_valid and rep.data_quality_ok

        if pipeline.risk_control_report:
            rc = pipeline.risk_control_report
            ctx.drawdown_pct = rc.drawdown_pct
            ctx.circuit_breaker_active = rc.circuit_breaker_active

        if pipeline.trade_log_report and pipeline.trade_log_report.order_count > 0:
            tl = pipeline.trade_log_report
            ctx.avg_slippage_pct = tl.avg_slippage_pct
            ctx.avg_fill_ratio = tl.avg_fill_ratio
        elif pipeline.execution_report and pipeline.execution_report.records:
            er = pipeline.execution_report
            ctx.avg_slippage_pct = er.avg_slippage_pct
            ctx.avg_fill_ratio = er.avg_fill_ratio

        if pipeline.cost_report:
            ctx.cost_blocked_count = pipeline.cost_report.blocked_count

        if pipeline.portfolio_report:
            pr = pipeline.portfolio_report
            ctx.portfolio_leverage = pr.notional_leverage
            ctx.max_correlation = pr.max_correlation

        if pipeline.evolution_report:
            ev = pipeline.evolution_report
            ctx.evolution_drift = ev.drift_detected
            ctx.projected_ic_12m = ev.projected_ic_12m
            ctx.decay_stage_count = sum(
                1 for s in ev.strategy_states if s.stage.value == "decay"
            )

        if pipeline.ops_report:
            op = pipeline.ops_report
            ctx.ops_healthy = op.healthy
            ctx.critical_alerts = op.critical_count

    def _evaluate_mode(self, mode_id: int, ctx: SurvivalContext) -> DeathModeStatus:
        info = DEATH_MODE_BY_ID[mode_id]
        evaluators = {
            1: self._check_data_pollution,
            2: self._check_overfitting,
            3: self._check_regime_drift,
            4: self._check_execution_distortion,
            5: self._check_risk_failure,
            6: self._check_liquidity,
            7: self._check_correlation_spike,
            8: self._check_leverage,
            9: self._check_human_intervention,
            10: self._check_system_failure,
            11: self._check_regulatory,
            12: self._check_counterparty_adaptation,
        }
        healthy, detail = evaluators[mode_id](ctx)
        return DeathModeStatus(
            mode_id=mode_id,
            name=info.name,
            healthy=healthy,
            detail=detail,
            source_module=info.source_module,
            diagnostic_priority=DIAGNOSTIC_ORDER.index(mode_id) + 1,
        )

    def _check_data_pollution(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if ctx.data_valid:
            return True, "data quality checks passed"
        return False, "; ".join(ctx.data_warnings[:3]) or "data validation failed"

    def _check_overfitting(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if not ctx.backtest_gate_configured:
            return False, "backtest quality gate not configured"
        return True, (
            f"OOS gate configured (min Sharpe {self.config.project.min_backtest_sharpe:.1f}); "
            "run scripts/run_backtest_validation.py"
        )

    def _check_regime_drift(self, ctx: SurvivalContext) -> tuple[bool, str]:
        level = ctx.resilience_level.lower()
        if level in ("safe", "halt", "critical"):
            return False, f"resilience level={ctx.resilience_level}"
        if ctx.resilience_warnings:
            return False, ctx.resilience_warnings[0]
        return True, f"regime health OK (level={ctx.resilience_level})"

    def _check_execution_distortion(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if not ctx.execution_enabled:
            return True, "execution disabled (paper mode)"
        if ctx.avg_slippage_pct > ctx.slippage_threshold_pct:
            return (
                False,
                f"avg slippage {ctx.avg_slippage_pct:.3f}% > "
                f"threshold {ctx.slippage_threshold_pct:.3f}%",
            )
        if ctx.avg_fill_ratio < 0.90:
            return False, f"avg fill ratio {ctx.avg_fill_ratio:.0%} below 90%"
        return True, f"slippage={ctx.avg_slippage_pct:.3f}% fill={ctx.avg_fill_ratio:.0%}"

    def _check_risk_failure(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if not ctx.risk_circuit_configured:
            return False, "drawdown circuit breaker not configured"
        if ctx.circuit_breaker_active:
            return False, f"circuit breaker active at {ctx.drawdown_pct:.1f}% drawdown"
        if ctx.drawdown_pct >= self.config.risk.drawdown_stop_pct:
            return False, f"drawdown {ctx.drawdown_pct:.1f}% at stop tier"
        return True, f"risk OK (DD={ctx.drawdown_pct:.1f}%, circuit configured)"

    def _check_liquidity(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if ctx.cost_blocked_count > 0:
            return False, f"{ctx.cost_blocked_count} signals blocked as untradable"
        if ctx.avg_fill_ratio < 0.80:
            return False, f"fill ratio {ctx.avg_fill_ratio:.0%} suggests liquidity stress"
        return True, "tradability and fill ratio within range"

    def _check_correlation_spike(self, ctx: SurvivalContext) -> tuple[bool, str]:
        crisis_threshold = 0.85
        if ctx.max_correlation >= crisis_threshold:
            return False, f"max pairwise correlation {ctx.max_correlation:.2f} >= {crisis_threshold}"
        return True, f"correlation OK (max={ctx.max_correlation:.2f})"

    def _check_leverage(self, ctx: SurvivalContext) -> tuple[bool, str]:
        limit = self.config.portfolio.max_notional_leverage
        if ctx.portfolio_leverage > limit:
            return (
                False,
                f"notional leverage {ctx.portfolio_leverage:.2f}x > limit {limit:.2f}x",
            )
        return True, f"leverage {ctx.portfolio_leverage:.2f}x <= limit {limit:.2f}x"

    def _check_human_intervention(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if ctx.manual_interventions > 0:
            return False, f"{ctx.manual_interventions} manual interventions in last 7 days"
        return True, "no recent manual interventions logged"

    def _check_system_failure(self, ctx: SurvivalContext) -> tuple[bool, str]:
        issues: list[str] = []
        if not ctx.mt5_connected:
            issues.append("MT5 disconnected")
        if not ctx.ops_healthy:
            issues.append("ops monitoring unhealthy")
        if ctx.critical_alerts > 0:
            issues.append(f"{ctx.critical_alerts} critical alerts")
        if issues:
            return False, "; ".join(issues)
        return True, "MT5 connected, ops healthy, no critical alerts"

    def _check_regulatory(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if ctx.regulatory_flags > 0:
            return False, f"{ctx.regulatory_flags} regulatory flag(s) active"
        return True, "no regulatory flags (manual review recommended)"

    def _check_counterparty_adaptation(self, ctx: SurvivalContext) -> tuple[bool, str]:
        if ctx.evolution_drift:
            return False, "evolution agent detected performance drift"
        if ctx.decay_stage_count > 0:
            return False, f"{ctx.decay_stage_count} strategy(ies) in decay stage"
        if ctx.projected_ic_12m is not None and ctx.projected_ic_12m < 0.02 and self.config.online_learning.enabled:
            return False, f"projected IC 12m={ctx.projected_ic_12m:.3f} below floor"
        return True, "alpha decay within expected range"

    def _weekly_checklist(self, ctx: SurvivalContext) -> list[WeeklyCheckItem]:
        mapping = [
            ("Data quality checks passed", 1, ctx.data_valid, "bar validation"),
            ("Regime state normal", 3, ctx.resilience_level.lower() not in ("safe", "halt", "critical"), ctx.resilience_level),
            (
                "Execution slippage within range",
                4,
                ctx.avg_slippage_pct <= ctx.slippage_threshold_pct,
                f"{ctx.avg_slippage_pct:.3f}%",
            ),
            (
                "Risk thresholds not breached",
                5,
                not ctx.circuit_breaker_active
                and ctx.drawdown_pct < self.config.risk.drawdown_stop_pct,
                f"DD={ctx.drawdown_pct:.1f}%",
            ),
            ("Liquidity indicators normal", 6, ctx.avg_fill_ratio >= 0.80 and ctx.cost_blocked_count == 0, f"fill={ctx.avg_fill_ratio:.0%}"),
            ("Correlation matrix normal", 7, ctx.max_correlation < 0.85, f"max={ctx.max_correlation:.2f}"),
            (
                "Leverage within limits",
                8,
                ctx.portfolio_leverage <= self.config.portfolio.max_notional_leverage,
                f"{ctx.portfolio_leverage:.2f}x",
            ),
            ("No abnormal manual intervention", 9, ctx.manual_interventions == 0, f"count={ctx.manual_interventions}"),
            ("System health 100%", 10, ctx.mt5_connected and ctx.ops_healthy, f"alerts={ctx.critical_alerts}"),
            ("No regulatory changes", 11, ctx.regulatory_flags == 0, "manual monitor"),
            (
                "Alpha decay within range",
                12,
                not ctx.evolution_drift and ctx.decay_stage_count == 0,
                f"drift={ctx.evolution_drift}",
            ),
            (
                "OOS performance matches expectations",
                2,
                ctx.backtest_gate_configured,
                "run backtest validation weekly",
            ),
        ]
        return [
            WeeklyCheckItem(name=name, passed=passed, detail=str(detail), death_mode_id=mode_id)
            for name, mode_id, passed, detail in mapping
        ]
