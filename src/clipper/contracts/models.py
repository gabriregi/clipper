"""Modelli Pydantic scambiati tra gli stadi (PLAN §13.3).

Convenzioni:
- i modelli sono immutabili e rifiutano campi sconosciuti;
- i tempi del transcript sono in secondi (come faster-whisper), quelli delle clip in ms;
- gli score sono su scala 0–100, come le soglie del quality gate (PLAN §5);
- i datetime sono sempre timezone-aware.
Limiti di lunghezza per piattaforma e blocklist non stanno qui: sono config (WP-15).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    StringConstraints,
    computed_field,
    model_validator,
)

from clipper.contracts.states import ClipState, Stage, idempotency_key

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Score = Annotated[float, Field(ge=0, le=100)]
Ratio = Annotated[float, Field(ge=0, le=1)]
Hashtag = Annotated[str, StringConstraints(pattern=r"^#[^\s#]+$")]

# Versione della chiave di publish: cambiarla permetterebbe di ripubblicare tutto.
PUBLISH_KEY_VERSION = "1"


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Platform(StrEnum):
    YOUTUBE = "youtube"
    TIKTOK = "tiktok"
    INSTAGRAM = "instagram"


class PublishMode(StrEnum):
    API = "api"
    ASSISTED = "assisted"


class SourceVideo(Contract):
    video_id: NonEmptyStr
    source_id: NonEmptyStr
    title: str | None = None
    duration_s: NonNegativeFloat | None = None
    is_live: bool = False
    published_at: AwareDatetime | None = None
    ingested_at: AwareDatetime
    state: ClipState = ClipState.DISCOVERED


class Word(Contract):
    word: str
    start: NonNegativeFloat
    end: NonNegativeFloat
    confidence: Ratio

    @model_validator(mode="after")
    def _end_after_start(self) -> Self:
        if self.end < self.start:
            raise ValueError(f"end ({self.end}) < start ({self.start})")
        return self


class Transcript(Contract):
    source_video_id: NonEmptyStr
    language: str | None = None
    words: tuple[Word, ...]

    @model_validator(mode="after")
    def _monotonic(self) -> Self:
        for prev, cur in zip(self.words, self.words[1:], strict=False):
            if cur.start < prev.start:
                raise ValueError(f"timestamp non monotoni: {cur.start} dopo {prev.start}")
        return self

    @property
    def text(self) -> str:
        return " ".join(w.word.strip() for w in self.words if w.word.strip())


class Candidate(Contract):
    start_ms: NonNegativeInt
    end_ms: NonNegativeInt
    text: str

    @model_validator(mode="after")
    def _positive_duration(self) -> Self:
        if self.end_ms <= self.start_ms:
            raise ValueError(f"end_ms ({self.end_ms}) <= start_ms ({self.start_ms})")
        return self

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


class SubScores(Contract):
    """Sotto-score 0–100; `None` se il segnale non è stato calcolato (es. LLM fuori dai top-K)."""

    hook_score: Score | None = None
    coherence_score: Score | None = None
    trend_score: Score | None = None
    emotional_peak: Score | None = None
    payoff: Score | None = None
    audio_peak: Score | None = None
    motion: Score | None = None


class CheckResult(Contract):
    name: NonEmptyStr
    passed: bool
    value: float | str | bool | None = None
    threshold: float | str | bool | None = None
    detail: str = ""


class ScoredClip(Contract):
    clip_id: NonEmptyStr
    source_video_id: NonEmptyStr
    candidate: Candidate
    score: Score
    sub_scores: SubScores
    check_results: tuple[CheckResult, ...] = ()
    state: ClipState = ClipState.SCORED
    storage_path: str | None = None

    @property
    def checks_passed(self) -> bool:
        return all(c.passed for c in self.check_results)


class PlatformTexts(Contract):
    youtube: NonEmptyStr
    tiktok: NonEmptyStr
    instagram: NonEmptyStr

    def for_platform(self, platform: Platform) -> str:
        text: str = getattr(self, platform.value)
        return text


class Hashtags(Contract):
    broad: tuple[Hashtag, ...] = ()
    niche: tuple[Hashtag, ...] = ()


class ClipMetadata(Contract):
    """Output strutturato dell'LLM per i metadata (PLAN §6)."""

    hook_text: NonEmptyStr
    titles: PlatformTexts
    captions: PlatformTexts
    hashtags: Hashtags
    claims: tuple[str, ...] = ()
    required_disclosures: tuple[str, ...] = ()
    # Ganci alternativi a `hook_text` da ruotare per l'A/B test (PLAN §6 e §9, ADR 0021).
    hook_variants: tuple[NonEmptyStr, ...] = ()


class PublishRequest(Contract):
    clip_id: NonEmptyStr
    source_video_id: NonEmptyStr
    platform: Platform
    account_id: NonEmptyStr
    publish_mode: PublishMode
    variant_id: str | None = None
    video_key: NonEmptyStr = Field(description="chiave dell'MP4 finale sullo storage")
    title: NonEmptyStr
    caption: str = ""
    hashtags: tuple[Hashtag, ...] = ()
    disclosures: tuple[str, ...] = ()
    is_branded_content: bool = False
    scheduled_at: AwareDatetime | None = None
    dry_run: bool = True

    @computed_field  # type: ignore[prop-decorator]
    @property
    def idempotency_key(self) -> str:
        """Una sola pubblicazione per `(clip, platform, account)`, qualunque variante."""
        return idempotency_key(
            self.source_video_id,
            Stage.PUBLISH,
            PUBLISH_KEY_VERSION,
            self.clip_id,
            self.platform,
            self.account_id,
        )


class PublishStatus(StrEnum):
    PUBLISHED = "published"
    SCHEDULED = "scheduled"
    DRY_RUN = "dry_run"
    ASSISTED_SENT = "assisted_sent"
    DUPLICATE = "duplicate"
    BLOCKED = "blocked"
    FAILED = "failed"


class PublishResult(Contract):
    clip_id: NonEmptyStr
    platform: Platform
    account_id: NonEmptyStr
    idempotency_key: NonEmptyStr
    status: PublishStatus
    platform_post_id: str | None = None
    permalink: str | None = None
    published_at: AwareDatetime | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.status is PublishStatus.FAILED and not self.error:
            raise ValueError("status=failed richiede error")
        if self.status is PublishStatus.PUBLISHED and not self.platform_post_id:
            raise ValueError("status=published richiede platform_post_id")
        return self


class MetricSnapshot(Contract):
    """Metriche di un post a un istante; `None` se la piattaforma non espone il valore."""

    post_id: NonEmptyStr
    platform: Platform
    ts: AwareDatetime
    views: NonNegativeInt
    avg_watch_time_s: NonNegativeFloat | None = None
    completion_rate: Ratio | None = None
    likes: NonNegativeInt | None = None
    shares: NonNegativeInt | None = None
    comments: NonNegativeInt | None = None
