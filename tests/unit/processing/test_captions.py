from __future__ import annotations

import re
from pathlib import Path

import pytest

from clipper.contracts import Candidate, Transcript, Word
from clipper.processing.captions import (
    BrandConfig,
    chunk_words,
    default_is_keyword,
    format_ass_time,
    generate_ass,
    write_ass,
)

ROOT = Path(__file__).resolve().parents[3]


def brand(**overrides: object) -> BrandConfig:
    data: dict[str, object] = {
        "canvas_width": 1080,
        "canvas_height": 1920,
        "font_name": "Test Sans",
        "font_size": 72,
        "font_color": "&H00FFFFFF",
        "highlight_color": "&H0000D7FF",
        "outline_color": "&H00000000",
        "outline_width": 4,
        "words_per_line_min": 2,
        "words_per_line_max": 4,
        "safe_bottom_fraction": 0.20,
        "safe_right_fraction": 0.12,
    }
    return BrandConfig(**(data | overrides))  # type: ignore[arg-type]


def w(word: str, start: float, end: float) -> Word:
    return Word(word=word, start=start, end=end, confidence=0.9)


def transcript(words: list[Word]) -> Transcript:
    return Transcript(source_video_id="fixture", language="en", words=tuple(words))


# --- BrandConfig -----------------------------------------------------------------


def test_brand_config_from_repo() -> None:
    b = BrandConfig.from_config(ROOT / "config")
    assert (b.canvas_width, b.canvas_height) == (1080, 1920)
    assert b.words_per_line_min <= b.words_per_line_max


def test_safe_zone_margins_from_fractions() -> None:
    b = brand(
        safe_bottom_fraction=0.20, safe_right_fraction=0.10, canvas_width=1000, canvas_height=2000
    )
    assert b.margin_v == 400
    assert b.margin_lr == 100


@pytest.mark.parametrize(("min_n", "max_n"), [(0, 4), (5, 4)])
def test_invalid_words_per_line_rejected(min_n: int, max_n: int) -> None:
    with pytest.raises(ValueError, match="words_per_line"):
        brand(words_per_line_min=min_n, words_per_line_max=max_n)


@pytest.mark.parametrize(("bottom", "right"), [(-0.1, 0.1), (1.0, 0.1), (0.1, 1.0)])
def test_invalid_safe_zone_fractions_rejected(bottom: float, right: float) -> None:
    with pytest.raises(ValueError, match="safe zone"):
        brand(safe_bottom_fraction=bottom, safe_right_fraction=right)


# --- format_ass_time ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "0:00:00.00"), (1.005, "0:00:01.00"), (61.5, "0:01:01.50"), (3661.99, "1:01:01.99")],
)
def test_format_ass_time(seconds: float, expected: str) -> None:
    assert format_ass_time(seconds) == expected


def test_format_ass_time_rejects_negative() -> None:
    with pytest.raises(ValueError, match="negativi"):
        format_ass_time(-0.1)


# --- chunk_words ---------------------------------------------------------------------


def make_words(n: int) -> list[Word]:
    return [w(f"w{i}", i * 0.3, i * 0.3 + 0.25) for i in range(n)]


@pytest.mark.parametrize(
    ("n", "expected_sizes"),
    [
        (8, [4, 4]),
        (9, [4, 5]),  # 4 + 4 + 1: l'ultima riga (1 parola) è sotto il minimo, si fonde nella
        # penultima (4 -> 5)
        (2, [2]),
        (5, [5]),  # 4 + 1: la riga da 1 si fonde nell'unica precedente (4 -> 5)
    ],
)
def test_chunk_sizes(n: int, expected_sizes: list[int]) -> None:
    chunks = chunk_words(make_words(n), min_n=2, max_n=4)
    assert [len(c) for c in chunks] == expected_sizes


def test_chunk_preserves_order_and_all_words() -> None:
    words = make_words(10)
    chunks = chunk_words(words, min_n=2, max_n=4)
    flat = [word for chunk in chunks for word in chunk]
    assert flat == words


def test_empty_input() -> None:
    assert chunk_words([], min_n=2, max_n=4) == []


# --- generate_ass ------------------------------------------------------------------


def test_header_has_correct_canvas_and_margins() -> None:
    ass = generate_ass(
        transcript([w("hello", 0, 0.4), w("there.", 0.4, 0.9)]),
        Candidate(start_ms=0, end_ms=900, text="x"),
        brand(),
    )
    assert "PlayResX: 1080" in ass
    assert "PlayResY: 1920" in ass
    style = next(line for line in ass.splitlines() if line.startswith("Style:"))
    fields = style.removeprefix("Style: ").split(",")
    margin_l, margin_r, margin_v = (int(x) for x in fields[-4:-1])
    b = brand()
    assert margin_v >= b.margin_v
    assert margin_l == margin_r == b.margin_lr


def test_timestamps_are_rebased_to_candidate_start() -> None:
    words = [w("one", 10.0, 10.4), w("two", 10.4, 10.8), w("three.", 10.8, 11.3)]
    candidate = Candidate(start_ms=10_000, end_ms=11_300, text="one two three")
    ass = generate_ass(transcript(words), candidate, brand())
    event = next(line for line in ass.splitlines() if line.startswith("Dialogue:"))
    start_field = event.split(",")[1]
    assert start_field == "0:00:00.00"  # 10.0s ribasato su un candidato che parte a 10.0s


def test_karaoke_tags_match_word_durations() -> None:
    words = [w("one", 0.0, 0.4), w("two", 0.4, 1.0), w("three.", 1.0, 1.3)]
    candidate = Candidate(start_ms=0, end_ms=1300, text="one two three")
    ass = generate_ass(transcript(words), candidate, brand())
    ks = re.findall(r"\\k(\d+)", ass)
    assert ks == ["40", "60", "30"]  # centisecondi = (end-start)*100


def test_keyword_gets_color_override() -> None:
    words = [w("just", 0.0, 0.3), w("AMAZING", 0.3, 0.9), w("stuff.", 0.9, 1.2)]
    candidate = Candidate(start_ms=0, end_ms=1200, text="just AMAZING stuff")
    ass = generate_ass(transcript(words), candidate, brand())
    dialogue = next(line for line in ass.splitlines() if line.startswith("Dialogue:"))
    assert r"\1c&H00D7FF&}AMAZING{\r}" in dialogue
    # "just" non è una parola chiave: il suo blocco karaoke non ha l'override di colore.
    assert r"\k30}just {\k60}{\1c" in dialogue


def test_default_is_keyword() -> None:
    assert default_is_keyword("AMAZING")
    assert default_is_keyword("unbelievable")
    assert not default_is_keyword("cat")
    assert not default_is_keyword("the")


def test_curly_braces_and_backslash_are_escaped() -> None:
    words = [w("wei{rd}", 0.0, 0.4), w("na\\me.", 0.4, 0.9)]
    candidate = Candidate(start_ms=0, end_ms=900, text="x")
    ass = generate_ass(transcript(words), candidate, brand())
    dialogue = next(line for line in ass.splitlines() if line.startswith("Dialogue:"))
    assert r"\{rd\}" in dialogue
    assert r"na\\me" in dialogue


def test_only_words_inside_the_candidate_window_are_included() -> None:
    words = [w("before", 0.0, 0.4), w("inside", 1.0, 1.4), w("after.", 5.0, 5.4)]
    candidate = Candidate(start_ms=1_000, end_ms=1_400, text="inside")
    ass = generate_ass(transcript(words), candidate, brand())
    assert "inside" in ass
    assert "before" not in ass
    assert "after" not in ass


def test_no_events_for_empty_window_still_produces_valid_header() -> None:
    ass = generate_ass(
        transcript([w("far", 100.0, 100.4)]), Candidate(start_ms=0, end_ms=1000, text="x"), brand()
    )
    assert "[Events]" in ass
    assert "Dialogue:" not in ass


def test_write_ass_creates_parent_dirs(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "dir" / "clip.ass"
    written = write_ass(
        transcript([w("hi.", 0.0, 0.3)]), Candidate(start_ms=0, end_ms=300, text="hi"), brand(), out
    )
    assert written == out
    assert out.exists()
    assert "Dialogue:" in out.read_text(encoding="utf-8")
