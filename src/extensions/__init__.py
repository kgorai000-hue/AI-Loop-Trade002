"""Future extension stubs (Lesson 22.4). Not wired into the live pipeline."""

from src.extensions.alt_data import AltDataEvent, AltDataProvider
from src.extensions.distributed import (
    EXTRACTION_CRITERIA,
    AgentServiceSpec,
    RemoteAgentStub,
    ServiceBoundary,
)
from src.extensions.hft import LatencyBudget, MicrostructureAnalyzer, OrderBookSnapshot

__all__ = [
    "EXTRACTION_CRITERIA",
    "AgentServiceSpec",
    "AltDataEvent",
    "AltDataProvider",
    "LatencyBudget",
    "MicrostructureAnalyzer",
    "OrderBookSnapshot",
    "RemoteAgentStub",
    "ServiceBoundary",
]
