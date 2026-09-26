from __future__ import annotations

from pathlib import Path

from clipper.ingestion.filters import IngestionFilters

ROOT = Path(__file__).resolve().parents[3]
FILTERS = IngestionFilters(min_duration_s=180)


def test_config_from_repo() -> None:
    assert IngestionFilters.from_config(ROOT / "config") == FILTERS


def test_accepts_a_normal_video() -> None:
    assert FILTERS.rejection_reason(600.0, False) is None


def test_rejects_native_shorts() -> None:
    reason = FILTERS.rejection_reason(45.0, False)
    assert reason is not None
    assert "Short" in reason


def test_boundary_duration_is_accepted() -> None:
    assert FILTERS.rejection_reason(180.0, False) is None


def test_just_below_boundary_is_rejected() -> None:
    assert FILTERS.rejection_reason(179.9, False) is not None


def test_rejects_live_regardless_of_duration() -> None:
    assert FILTERS.rejection_reason(6000.0, True) == "live in corso"


def test_unknown_duration_is_accepted_if_not_live() -> None:
    """Nessuna durata (enrichment fallito?) non è di per sé un motivo di scarto."""
    assert FILTERS.rejection_reason(None, False) is None
