"""Richiede `docker compose up -d` e ffmpeg con libass installato."""

from __future__ import annotations

import pytest

from clipper.doctor import run_checks
from clipper.settings import Settings

pytestmark = pytest.mark.integration


def test_doctor_all_green() -> None:
    results = run_checks(Settings())
    failed = [r for r in results if not r.ok]
    assert not failed, failed
