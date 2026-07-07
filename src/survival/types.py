from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DeathModeInfo:
    """Appendix B death mode metadata."""

    mode_id: int
    name: str
    name_ja: str
    definition: str
    symptoms: tuple[str, ...]
    prevention: tuple[str, ...]
    source_module: str


@dataclass
class DeathModeStatus:
    mode_id: int
    name: str
    healthy: bool
    detail: str
    source_module: str
    diagnostic_priority: int


@dataclass
class WeeklyCheckItem:
    """Appendix B weekly health checklist row."""

    name: str
    passed: bool
    detail: str
    death_mode_id: int


@dataclass
class SurvivalReport:
    modes: list[DeathModeStatus] = field(default_factory=list)
    weekly_checklist: list[WeeklyCheckItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def overall_healthy(self) -> bool:
        return all(m.healthy for m in self.modes)

    @property
    def failed_modes(self) -> list[DeathModeStatus]:
        return [m for m in self.modes if not m.healthy]
