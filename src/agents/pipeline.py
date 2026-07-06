from __future__ import annotations

import logging
from dataclasses import dataclass, field

from src.agents.execution_agent import ExecutionAgent
from src.agents.monitor_agent import MonitorAgent
from src.agents.position_agent import PositionAgent
from src.agents.regime_agent import RegimeAgent
from src.agents.research_agent import ResearchAgent
from src.agents.risk_agent import RiskAgent
from src.agents.portfolio_agent import PortfolioAgent
from src.core.config import AppConfig
from src.core.mt5_connector import MT5Connector
from src.core.types import (
    DecisionReport,
    ExecutionPlan,
    MonitorReport,
    PositionAction,
    RegimeAssessment,
    RiskDecision,
    SymbolStatsReport,
    TradeSignal,
)
from src.agents.decision_agent import DecisionAgent
from src.agents.hedging_agent import HedgeReport, HedgingAgent
from src.data.store import OHLCVStore
from src.execution.cost_model import CostModel
from src.execution.exceptions import ExecutionError
from src.market.symbol_info import fetch_market_symbol_info
from src.stats.returns import log_returns
from src.stats.risk import volatility

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    research_reports: list[SymbolStatsReport] = field(default_factory=list)
    market_regime: RegimeAssessment | None = None
    regime_map: dict[str, RegimeAssessment] = field(default_factory=dict)
    raw_signals: list[TradeSignal] = field(default_factory=list)
    signals: list[TradeSignal] = field(default_factory=list)
    decision_reports: list[DecisionReport] = field(default_factory=list)
    risk_decisions: list[RiskDecision] = field(default_factory=list)
    execution_plans: list[ExecutionPlan] = field(default_factory=list)
    monitor_reports: list[MonitorReport] = field(default_factory=list)
    position_actions: list[PositionAction] = field(default_factory=list)
    hedge_report: HedgeReport | None = None


class TradingPipeline:
    """Lesson 02-03 lifecycle with Research + Regime routing."""

    def __init__(
        self,
        config: AppConfig,
        connector: MT5Connector,
        store: OHLCVStore,
    ) -> None:
        self.config = config
        self.connector = connector
        self.store = store
        self.cost_model = CostModel(config)
        self.research_agent = ResearchAgent(config, store)
        self.regime_agent = RegimeAgent(config, store)
        self.portfolio_agent = PortfolioAgent(config, store)
        self.risk_agent = RiskAgent(config, connector, store)
        self.decision_agent = DecisionAgent(config, connector, store, self.risk_agent)
        self.execution_agent = ExecutionAgent(config, connector, self.cost_model)
        self.monitor_agent = MonitorAgent(config)
        self.position_agent = PositionAgent(config, connector, store)
        self.hedging_agent = HedgingAgent(config, connector, store)

    def run(self, symbols: list[str] | None = None) -> PipelineResult:
        symbols = symbols or self.config.symbols
        result = PipelineResult()

        result.research_reports = self.research_agent.analyze_all(symbols)
        logger.info("ResearchAgent: %d report(s)", len(result.research_reports))

        result.market_regime = self.regime_agent.assess_market_proxy()
        if result.market_regime:
            logger.info(
                "RegimeAgent market proxy %s: %s strategy=%s scale=%.0f%% (%s)",
                result.market_regime.symbol,
                result.market_regime.regime.value,
                result.market_regime.selected_strategy.value,
                result.market_regime.position_scale * 100,
                result.market_regime.reason,
            )

        for symbol in symbols:
            assessment = self.regime_agent.assess(symbol)
            if assessment is not None:
                result.regime_map[symbol] = assessment

        result.raw_signals = self.portfolio_agent.scan(symbols, result.regime_map)
        logger.info("PortfolioAgent: %d raw signal(s)", len(result.raw_signals))

        result.signals, result.decision_reports = self.decision_agent.decide(result.raw_signals)
        logger.info(
            "DecisionAgent: %d sized signal(s), %d report(s)",
            len(result.signals),
            len(result.decision_reports),
        )

        for signal in result.signals:
            regime = result.regime_map.get(signal.symbol)
            requested = signal.requested_lots if signal.requested_lots is not None else self.config.trading.default_lots
            risk = self.risk_agent.review(signal, requested, regime)
            result.risk_decisions.append(risk)
            if risk.approved_lots <= 0:
                logger.info("RiskAgent rejected %s: %s", signal.symbol, risk.reason)
                continue

            symbol_info = fetch_market_symbol_info(self.connector, self.config, signal.symbol)
            bars = self.store.get_recent_bars(
                signal.symbol,
                self.config.stats.analysis_timeframe,
                self.config.stats.min_bars,
            )
            closes = [float(b["close"]) for b in bars]
            rets = log_returns(closes)
            daily_vol = volatility(rets, annualize=False) if len(rets) else 0.02

            plan = self.execution_agent.plan(signal, risk, symbol_info, daily_vol)
            try:
                executed = self.execution_agent.execute(plan)
            except ExecutionError as exc:
                logger.error("ExecutionAgent failed for %s: %s", signal.symbol, exc)
                executed = plan
            result.execution_plans.append(executed)

            monitor = self.monitor_agent.review(executed)
            result.monitor_reports.append(monitor)

        result.position_actions = self.position_agent.review_positions()

        if self.config.hedging.enabled:
            result.hedge_report = self.hedging_agent.assess(result.signals)
            if result.hedge_report.recommendation:
                logger.info(
                    "HedgingAgent: %s",
                    result.hedge_report.recommendation.reason,
                )

        return result
