from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from clipper.contracts import (
    Candidate,
    CheckResult,
    ClipMetadata,
    ClipState,
    MetricSnapshot,
    Platform,
    PublishMode,
    PublishRequest,
    PublishResult,
    PublishStatus,
    ScoredClip,
    SourceVideo,
    Stage,
    SubScores,
    Transcript,
    Word,
    idempotency_key,
)

NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)


def w(word: str, start: float, end: float, confidence: float = 0.9) -> Word:
    return Word(word=word, start=start, end=end, confidence=confidence)


# --- SourceVideo ---------------------------------------------------------------


def test_source_video_defaults_to_discovered() -> None:
    video = SourceVideo(video_id="abc", source_id="UC1", ingested_at=NOW)
    assert video.state is ClipState.DISCOVERED


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError):
        SourceVideo(video_id="abc", source_id="UC1", ingested_at=datetime(2026, 9, 26))


def test_models_are_frozen_and_strict() -> None:
    video = SourceVideo(video_id="abc", source_id="UC1", ingested_at=NOW)
    with pytest.raises(ValidationError):
        video.video_id = "other"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        SourceVideo(video_id="abc", source_id="UC1", ingested_at=NOW, unknown=1)  # type: ignore[call-arg]


# --- Transcript ----------------------------------------------------------------


def test_word_end_before_start_rejected() -> None:
    with pytest.raises(ValidationError, match="end"):
        w("ciao", 2.0, 1.0)


@pytest.mark.parametrize("confidence", [-0.1, 1.1])
def test_word_confidence_range(confidence: float) -> None:
    with pytest.raises(ValidationError):
        w("ciao", 0.0, 1.0, confidence)


def test_transcript_text_and_roundtrip() -> None:
    t = Transcript(
        source_video_id="abc",
        language="en",
        words=(w(" Hello", 0.0, 0.4), w(" world", 0.4, 0.9)),
    )
    assert t.text == "Hello world"
    assert Transcript.model_validate_json(t.model_dump_json()) == t


def test_transcript_requires_monotonic_timestamps() -> None:
    with pytest.raises(ValidationError, match="monotoni"):
        Transcript(source_video_id="abc", words=(w("b", 1.0, 1.5), w("a", 0.5, 0.9)))


# --- Candidate / ScoredClip ----------------------------------------------------


def test_candidate_duration() -> None:
    assert Candidate(start_ms=1_000, end_ms=31_000, text="x").duration_ms == 30_000


@pytest.mark.parametrize(("start", "end"), [(5, 5), (10, 5), (-1, 5)])
def test_candidate_invalid_bounds(start: int, end: int) -> None:
    with pytest.raises(ValidationError):
        Candidate(start_ms=start, end_ms=end, text="x")


@pytest.mark.parametrize("value", [-1, 100.5])
def test_scores_are_0_100(value: float) -> None:
    with pytest.raises(ValidationError):
        SubScores(hook_score=value)


def test_sub_scores_optional_and_named_as_opusclip() -> None:
    assert set(SubScores.model_fields) == {
        "hook_score",
        "coherence_score",
        "trend_score",
        "emotional_peak",
        "payoff",
        "audio_peak",
        "motion",
    }
    assert SubScores().hook_score is None


def test_scored_clip_checks_passed() -> None:
    clip = ScoredClip(
        clip_id="c1",
        source_video_id="abc",
        candidate=Candidate(start_ms=0, end_ms=20_000, text="x"),
        score=88,
        sub_scores=SubScores(hook_score=90),
        check_results=(
            CheckResult(name="duration", passed=True, value=20.0, threshold=60.0),
            CheckResult(name="blackdetect", passed=False, detail="3 s di nero"),
        ),
    )
    assert clip.state is ClipState.SCORED
    assert not clip.checks_passed
    assert ScoredClip.model_validate_json(clip.model_dump_json()) == clip


# --- ClipMetadata ----------------------------------------------------------------

METADATA_JSON: dict[str, Any] = {
    "hook_text": "He gave away 1 million dollars",
    "titles": {"youtube": "t yt", "tiktok": "t tt", "instagram": "t ig"},
    "captions": {"youtube": "c yt", "tiktok": "c tt", "instagram": "c ig"},
    "hashtags": {"broad": ["#MrBeast"], "niche": ["#EndChildLabor"]},
    "claims": ["he gave away 1 million dollars"],
    "required_disclosures": ["#ad"],
}


def test_clip_metadata_accepts_plan_schema() -> None:
    meta = ClipMetadata.model_validate(METADATA_JSON)
    assert meta.titles.for_platform(Platform.TIKTOK) == "t tt"
    assert meta.hashtags.broad == ("#MrBeast",)


@pytest.mark.parametrize("tag", ["MrBeast", "#Mr Beast", "#", "##x"])
def test_hashtag_format(tag: str) -> None:
    data = {**METADATA_JSON, "hashtags": {"broad": [tag], "niche": []}}
    with pytest.raises(ValidationError):
        ClipMetadata.model_validate(data)


def test_clip_metadata_requires_every_platform() -> None:
    data = {**METADATA_JSON, "titles": {"youtube": "a", "tiktok": "b"}}
    with pytest.raises(ValidationError):
        ClipMetadata.model_validate(data)


def test_clip_metadata_json_schema_is_exportable() -> None:
    schema = ClipMetadata.model_json_schema()
    assert set(schema["required"]) >= {"hook_text", "titles", "captions", "hashtags"}


# --- Publish -------------------------------------------------------------------


def publish_request(**overrides: Any) -> PublishRequest:
    data: dict[str, Any] = {
        "clip_id": "c1",
        "source_video_id": "abc",
        "platform": Platform.YOUTUBE,
        "account_id": "acc1",
        "publish_mode": PublishMode.API,
        "video_key": "render/abc/v1/c1.mp4",
        "title": "titolo",
    }
    return PublishRequest(**(data | overrides))


def test_publish_request_is_dry_run_by_default() -> None:
    assert publish_request().dry_run is True


def test_publish_key_depends_on_clip_platform_account_only() -> None:
    base = publish_request()
    assert base.idempotency_key == idempotency_key(
        "abc", Stage.PUBLISH, "1", "c1", "youtube", "acc1"
    )
    same = publish_request(variant_id="v2", title="altro", scheduled_at=NOW)
    assert same.idempotency_key == base.idempotency_key
    for change in ({"clip_id": "c2"}, {"platform": Platform.TIKTOK}, {"account_id": "acc2"}):
        assert publish_request(**change).idempotency_key != base.idempotency_key


def test_publish_key_in_serialized_output() -> None:
    req = publish_request()
    assert req.model_dump()["idempotency_key"] == req.idempotency_key


def publish_result(**overrides: Any) -> PublishResult:
    data: dict[str, Any] = {
        "clip_id": "c1",
        "platform": Platform.YOUTUBE,
        "account_id": "acc1",
        "idempotency_key": "publish:x",
        "status": PublishStatus.DRY_RUN,
    }
    return PublishResult(**(data | overrides))


def test_publish_result_consistency() -> None:
    assert publish_result().status is PublishStatus.DRY_RUN
    with pytest.raises(ValidationError, match="error"):
        publish_result(status=PublishStatus.FAILED)
    with pytest.raises(ValidationError, match="platform_post_id"):
        publish_result(status=PublishStatus.PUBLISHED)
    ok = publish_result(status=PublishStatus.PUBLISHED, platform_post_id="yt1", published_at=NOW)
    assert ok.platform_post_id == "yt1"


# --- MetricSnapshot ------------------------------------------------------------


def test_metric_snapshot_optional_platform_fields() -> None:
    snap = MetricSnapshot(post_id="p1", platform=Platform.TIKTOK, ts=NOW, views=1_000, shares=3)
    assert snap.completion_rate is None


@pytest.mark.parametrize(("field", "value"), [("views", -1), ("completion_rate", 1.5)])
def test_metric_snapshot_ranges(field: str, value: float) -> None:
    data: dict[str, Any] = {"post_id": "p1", "platform": "youtube", "ts": NOW, "views": 1}
    with pytest.raises(ValidationError):
        MetricSnapshot.model_validate(data | {field: value})
