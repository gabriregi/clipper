"""Filtri di ingestion (PLAN §3): scarta gli Shorts nativi e i live in corso."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from clipper.settings import load_yaml_config


@dataclass(frozen=True, slots=True)
class IngestionFilters:
    min_duration_s: float

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> IngestionFilters:
        data = load_yaml_config("ingestion", config_dir)["filters"]
        return cls(min_duration_s=float(data["min_duration_s"]))

    def rejection_reason(self, duration_s: float | None, is_live: bool) -> str | None:
        """None se il video passa; altrimenti il motivo dello scarto, da loggare."""
        if is_live:
            return "live in corso"
        if duration_s is not None and duration_s < self.min_duration_s:
            return f"durata {duration_s:.0f}s sotto il minimo di {self.min_duration_s:.0f}s (Short)"
        return None
