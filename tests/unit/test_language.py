"""Riconoscimento della lingua dei testi generati (ADR 0022). Esempi reali da test_mio5."""

from __future__ import annotations

import pytest

from clipper.language import is_other_language, language_name


def test_language_name() -> None:
    assert language_name("en") == "English"
    assert language_name("it-IT") == "Italian"
    assert language_name("sw") == "sw"
    assert language_name(None) is None


@pytest.mark.parametrize(
    "text",
    [
        "Apple lo cancellò. Io lo costruii.",
        "Cosa fanno questi puntini?",
        "Ho trasformato la mia scrivania in un mostro",
        "Sapevi che Apple ha cancellato l'AirPower nel 2019?",
    ],
)
def test_italian_on_english_video_is_flagged(text: str) -> None:
    assert is_other_language(text, "en")


@pytest.mark.parametrize(
    "text",
    [
        "Charge 3 devices at once?",
        "This desk punishes you for checking your phone",
        "Built a cable system that fails",
        "Why Apple killed AirPower",
        "3 Hidden Desk Features",  # nessuna parola funzionale: mai segnalato
        "AirPower",
    ],
)
def test_english_titles_pass(text: str) -> None:
    assert not is_other_language(text, "en")


def test_unknown_or_missing_expected_language_never_flags() -> None:
    assert not is_other_language("Cosa fanno questi puntini?", None)
    assert not is_other_language("Cosa fanno questi puntini?", "sw")


def test_italian_video_accepts_italian() -> None:
    assert not is_other_language("Apple lo cancellò. Io lo costruii.", "it")
    assert is_other_language("This desk punishes you for checking your phone", "it")
