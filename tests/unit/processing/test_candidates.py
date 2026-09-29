from __future__ import annotations

from pathlib import Path

import pytest

from clipper.contracts import Transcript, Word
from clipper.processing.candidates import CandidateConfig, generate_candidates, is_sentence_end

ROOT = Path(__file__).resolve().parents[3]


def words_from_text(text: str, word_dur: float = 0.4, gap: float = 0.05) -> tuple[Word, ...]:
    """Un transcript sintetico: ogni token dura `word_dur` s, separato da `gap` s di silenzio."""
    words = []
    t = 0.0
    for token in text.split():
        words.append(Word(word=token, start=t, end=t + word_dur, confidence=0.95))
        t += word_dur + gap
    return tuple(words)


def transcript(text: str, **kw: float) -> Transcript:
    return Transcript(source_video_id="fixture", language="en", words=words_from_text(text, **kw))


CONFIG = CandidateConfig(min_duration_s=20, max_duration_s=45, scene_snap_tolerance_s=1.0)

# Frasi brevi ripetute fino a superare abbondantemente 60s di parlato (0.45s/parola).
LONG_TEXT = " ".join(
    f"This is sentence number {i} and it keeps going on for a while." for i in range(1, 40)
)


def test_config_from_repo() -> None:
    """La config del repo si carica ed è coerente; i valori sono una scelta editoriale (ADR 0016)
    e non vanno fissati qui, altrimenti ogni ritocco della durata rompe un test."""
    config = CandidateConfig.from_config(ROOT / "config")
    assert 0 < config.min_duration_s < config.max_duration_s
    assert config.scene_snap_tolerance_s >= 0


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("car.", True),
        ("out!", True),
        ("really?", True),
        ("car", False),
        ("Mr.", True),
        ('"out."', True),
    ],
)
def test_is_sentence_end(word: str, expected: bool) -> None:
    assert is_sentence_end(word) is expected


def test_no_candidate_cuts_mid_word() -> None:
    t = transcript(LONG_TEXT)
    starts = [w.start for w in t.words]
    ends = [w.end for w in t.words]
    for c in generate_candidates(t, CONFIG):
        assert any(abs(c.start_ms / 1000 - s) < 1e-6 for s in starts)
        assert any(abs(c.end_ms / 1000 - e) < 1e-6 for e in ends)


def test_durations_within_configured_limits() -> None:
    t = transcript(LONG_TEXT)
    for c in generate_candidates(t, CONFIG):
        duration_s = c.duration_ms / 1000
        assert CONFIG.min_duration_s <= duration_s <= CONFIG.max_duration_s


def test_produces_at_least_one_candidate_for_long_transcript() -> None:
    assert len(generate_candidates(transcript(LONG_TEXT), CONFIG)) > 0


def test_empty_transcript_yields_no_candidates() -> None:
    assert generate_candidates(transcript(""), CONFIG) == []


def test_short_transcript_yields_no_candidates() -> None:
    """Meno di min_duration_s di parlato: nessuna finestra può rispettare il minimo."""
    assert generate_candidates(transcript("just a few words here"), CONFIG) == []


def test_includes_every_sentence_boundary_end_that_fits() -> None:
    """Due frasi, entrambe le fini rientrano nei limiti: il pool deve avere entrambi i tagli."""
    text = " ".join(["word"] * 50) + "." + " " + " ".join(["more"] * 40) + "."
    t = transcript(text, word_dur=0.4, gap=0.05)
    candidates = generate_candidates(t, CONFIG)
    sentence_end_indices = [i + 1 for i, w in enumerate(t.words) if is_sentence_end(w.word)]
    assert len(sentence_end_indices) == 2
    expected_ends_ms = {round(t.words[i - 1].end * 1000) for i in sentence_end_indices}
    starting_at_zero = {c.end_ms for c in candidates if c.start_ms == 0}
    assert expected_ends_ms <= starting_at_zero


def test_falls_back_to_word_boundary_without_punctuation() -> None:
    """Senza punteggiatura l'unico confine di frase è la fine del transcript: se dista troppo
    (qui 200s, oltre il massimo di 60s) si cade su un confine di parola qualunque, mai a metà."""
    text = " ".join(f"word{i}" for i in range(2000))  # nessun punto fermo, ~200s di parlato
    t = transcript(text, word_dur=0.1, gap=0.0)
    candidates = generate_candidates(t, CONFIG)
    assert candidates
    ends = {w.end for w in t.words}
    for c in candidates:
        assert any(abs(c.end_ms / 1000 - e) < 1e-6 for e in ends)
        assert CONFIG.min_duration_s <= c.duration_ms / 1000 <= CONFIG.max_duration_s
    # nessuno dei candidati arriva fino alla fine "naturale": era l'unico confine di frase,
    # ma a 200s è troppo lontano dall'inizio per stare nella finestra di 60s al massimo.
    assert not any(c.end_ms == round(t.words[-1].end * 1000) for c in candidates)


def test_scene_cut_adds_an_extra_end_point_near_it() -> None:
    """Un cambio scena vicino a una fine valida rende disponibile un taglio compatibile con
    il range di durata, anche quando non coincide con un confine di frase."""
    text = " ".join(f"word{i}" for i in range(200)) + "."  # un'unica, lunghissima frase
    t = transcript(text, word_dur=0.3, gap=0.0)

    mid_word = t.words[100]
    scene_cut = (mid_word.start + mid_word.end) / 2  # a metà della parola: mai un confine esatto
    with_scene = generate_candidates(t, CONFIG, scene_boundaries_s=[scene_cut])

    assert with_scene
    assert any(
        abs(c.end_ms / 1000 - scene_cut) <= CONFIG.scene_snap_tolerance_s for c in with_scene
    )


def test_scene_cut_beyond_tolerance_is_ignored() -> None:
    text = " ".join(f"word{i}" for i in range(120)) + "."
    t = transcript(text, word_dur=0.3, gap=0.0)
    without_scene = {c.end_ms for c in generate_candidates(t, CONFIG)}
    far_away_cut = t.words[-1].end + 1000  # ben oltre la durata del transcript
    with_scene = {
        c.end_ms for c in generate_candidates(t, CONFIG, scene_boundaries_s=[far_away_cut])
    }
    assert with_scene == without_scene


def test_no_duplicate_spans() -> None:
    t = transcript(LONG_TEXT)
    candidates = generate_candidates(t, CONFIG)
    spans = [(c.start_ms, c.end_ms) for c in candidates]
    assert len(spans) == len(set(spans))


def test_config_rejects_inverted_bounds() -> None:
    with pytest.raises(ValueError, match="min_duration_s"):
        CandidateConfig(min_duration_s=60, max_duration_s=15, scene_snap_tolerance_s=1.0)


@pytest.mark.parametrize(("min_s", "max_s"), [(0, 30), (-1, 30), (10, 0)])
def test_config_rejects_non_positive_bounds(min_s: float, max_s: float) -> None:
    with pytest.raises(ValueError, match="positive"):
        CandidateConfig(min_duration_s=min_s, max_duration_s=max_s, scene_snap_tolerance_s=1.0)


def test_candidate_text_matches_word_span() -> None:
    t = transcript(LONG_TEXT)
    candidates = generate_candidates(t, CONFIG)
    assert candidates
    assert all(c.text for c in candidates)
    assert "sentence" in candidates[0].text
