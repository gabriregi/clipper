from __future__ import annotations

from clipper.contracts import Candidate, CheckResult, ScoredClip, SubScores
from clipper.review_bot.formatting import (
    build_review_card,
    format_decision_outcome,
    format_dlq_alert,
    format_timeout_outcome,
    format_title_applied,
    format_title_prompt,
    review_keyboard,
)


def clip(**overrides: object) -> ScoredClip:
    data: dict[str, object] = {
        "clip_id": "c1",
        "source_video_id": "vid1",
        "candidate": Candidate(start_ms=0, end_ms=30_000, text="He gave away a car."),
        "score": 82,
        "sub_scores": SubScores(hook_score=70),
        "check_results": (),
    }
    return ScoredClip(**(data | overrides))  # type: ignore[arg-type]


def test_keyboard_layout_and_callback_data() -> None:
    keyboard = review_keyboard("c1")
    assert len(keyboard) == 2
    approve, reject = keyboard[0]
    (edit,) = keyboard[1]
    assert approve.callback_data == "approve:c1"
    assert reject.callback_data == "reject:c1"
    assert edit.callback_data == "edit_title:c1"


def test_card_includes_clip_id_score_and_duration() -> None:
    card = build_review_card(clip())
    assert "c1" in card.text
    assert "82" in card.text
    assert "30s" in card.text
    assert card.keyboard == review_keyboard("c1")


def test_card_includes_watch_url_when_given() -> None:
    card = build_review_card(clip(), watch_url="https://example.com/c1.mp4")
    assert "https://example.com/c1.mp4" in card.text


def test_card_omits_watch_url_when_not_given() -> None:
    card = build_review_card(clip())
    assert "http" not in card.text


def test_card_flags_failed_checks() -> None:
    checks = (
        CheckResult(name="duration", passed=True),
        CheckResult(name="blackdetect", passed=False, detail="3s di nero"),
    )
    card = build_review_card(clip(check_results=checks))
    assert "blackdetect" in card.text
    assert "duration" not in card.text.split("Check falliti")[-1]


def test_card_has_no_warning_when_all_checks_pass() -> None:
    checks = (CheckResult(name="duration", passed=True),)
    card = build_review_card(clip(check_results=checks))
    assert "Check falliti" not in card.text


def test_decision_outcome_text() -> None:
    assert "Approvata" in format_decision_outcome("approve", "c1")
    assert "Scartata" in format_decision_outcome("reject", "c1")
    assert "c1" in format_decision_outcome("approve", "c1")


def test_title_prompt_mentions_clip_id_at_the_end() -> None:
    """`app.py` estrae il clip_id da questo prompt con una regex: deve restare a fine riga."""
    prompt = format_title_prompt("c1")
    assert prompt.rstrip(".").endswith("c1")


def test_title_applied_mentions_new_title() -> None:
    text = format_title_applied("c1", "Nuovo titolo")
    assert "c1" in text
    assert "Nuovo titolo" in text


def test_timeout_outcome_matches_default_decision() -> None:
    assert "approvata" in format_timeout_outcome("c1", "approve")
    assert "scartata" in format_timeout_outcome("c1", "reject")


def test_dlq_alert_includes_all_fields() -> None:
    text = format_dlq_alert("processing", "processing:abc", 5, "HTTP 500")
    assert "processing" in text
    assert "processing:abc" in text
    assert "5" in text
    assert "HTTP 500" in text


def test_dlq_alert_truncates_long_errors() -> None:
    text = format_dlq_alert("processing", "k", 1, "x" * 10_000)
    assert len(text) < 1000
