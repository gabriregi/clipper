"""Orchestrazione del singolo video: audio -> ASR -> candidati -> scoring -> caption -> render.

Lo scoring (WP-10, ADR 0015) ordina i candidati, l'LLM rifinisce i tagli delle migliori
(ADR 0016) e `select_non_overlapping` sceglie fino a `max_clips` clip sopra la soglia di
qualità, senza sovrapposizioni; `clip_00` è la migliore. Senza reframe (crop
centrale, WP-13 lo sostituirà). È la pipeline dietro `clipper process <file>` (WP-11).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import structlog

from clipper.contracts import ASRProvider, Candidate, LLMProvider, Transcript
from clipper.llm.base import LLMUnavailableError
from clipper.processing.asr import ASRConfig, FasterWhisperProvider
from clipper.processing.audio import extract_audio
from clipper.processing.candidates import CandidateConfig, generate_candidates
from clipper.processing.captions import BrandConfig, write_ass
from clipper.processing.reframe import (
    FaceDetector,
    ReframeConfig,
    detect_face_center_x,
    load_detector,
)
from clipper.processing.render import RenderConfig, render_clip
from clipper.processing.scoring import (
    REPORT_NAME,
    RankedClip,
    ScoringConfig,
    loudness_per_window,
    refine_top,
    score_candidates,
    select_non_overlapping,
    write_report,
)

AUDIO_FILENAME = "audio.wav"


def with_duration(
    candidate_config: CandidateConfig,
    scoring_config: ScoringConfig,
    min_s: float | None,
    max_s: float | None,
) -> tuple[CandidateConfig, ScoringConfig]:
    """Sovrascrive la durata per un solo run (`--min-duration`/`--max-duration`).

    I limiti duri dei candidati e la durata ideale dello scoring diventano lo stesso
    intervallo: chi chiede "clip da ~30 s" vuole che anche il punteggio premi quella durata.
    """
    if min_s is None and max_s is None:
        return candidate_config, scoring_config
    lo = min_s if min_s is not None else candidate_config.min_duration_s
    hi = max_s if max_s is not None else candidate_config.max_duration_s
    new_candidates = replace(candidate_config, min_duration_s=lo, max_duration_s=hi)
    signals = replace(scoring_config.signals, preferred_min_s=lo, preferred_max_s=hi)
    return new_candidates, replace(scoring_config, signals=signals)


log = structlog.get_logger(__name__)


def process_video(
    source: Path,
    out_dir: Path,
    *,
    ffmpeg_bin: str,
    asr_config: ASRConfig,
    candidate_config: CandidateConfig,
    scoring_config: ScoringConfig,
    brand: BrandConfig,
    render_config: RenderConfig,
    asr_provider: ASRProvider | None = None,
    llm: LLMProvider | None = None,
    reframe_config: ReframeConfig | None = None,
    face_detector: FaceDetector | None = None,
    max_clips: int = 3,
) -> list[Path]:
    """Produce fino a `max_clips` file MP4 in `out_dir`, dal migliore; restituisce i percorsi.

    Scrive anche `scores.json` con le clip scelte e il ranking. Se l'LLM non è
    raggiungibile si ripiega sul solo pre-filtro invece di fermarsi. Con `reframe_config`
    il crop si centra sul volto (ADR 0017); `face_detector` sostituisce YuNet nei test.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    audio_path = extract_audio(
        ffmpeg_bin,
        source,
        out_dir / AUDIO_FILENAME,
        sample_rate=asr_config.audio_sample_rate,
        channels=asr_config.audio_channels,
    )

    provider = asr_provider or FasterWhisperProvider(asr_config)
    transcript = provider.transcribe(audio_path, asr_config.language)
    # Rilascia il modello Whisper prima dell'LLM: condividono la VRAM (ADR 0008).
    del provider

    candidates = generate_candidates(transcript, candidate_config)
    if not candidates:
        return []

    loudness = loudness_per_window(audio_path, scoring_config.signals.audio)
    ranked, llm_used = _rank(
        candidates, transcript, scoring_config, candidate_config, loudness, llm
    )
    chosen = select_non_overlapping(
        ranked,
        max_clips,
        scoring_config.min_gap_s,
        max_overlap_s=scoring_config.max_overlap_s,
        # Soglia e filtro hanno senso solo sugli score combinati con il giudizio dell'LLM.
        min_score=scoring_config.min_score if llm_used else None,
        judged_only=llm_used,
    )

    detector = face_detector
    if detector is None and reframe_config is not None:
        detector = load_detector(reframe_config)

    outputs: list[Path] = []
    crops: list[float | None] = []
    for i, item in enumerate(chosen):
        candidate = item.candidate
        start_s, end_s = candidate.start_ms / 1000, candidate.end_ms / 1000
        center_x = _face_center(source, start_s, end_s, detector, reframe_config)
        log.info("reframe_center", stage="processing", clip_id=item.clip.clip_id, center_x=center_x)
        ass_path = write_ass(
            transcript, candidate, brand, out_dir / f"clip_{i:02d}.ass", title=item.title
        )
        output_path = out_dir / f"clip_{i:02d}.mp4"
        render_clip(
            ffmpeg_bin,
            source,
            output_path,
            start_s=start_s,
            end_s=end_s,
            ass_path=ass_path,
            config=render_config,
            crop_center_x=center_x,
            fonts_dir=brand.fonts_dir,
        )
        outputs.append(output_path)
        crops.append(center_x)

    write_report(
        out_dir / REPORT_NAME,
        ranked,
        list(zip(chosen, outputs, strict=True)),
        llm_used=llm_used,
        top_n=scoring_config.report_top_n,
        crop_centers=crops,
    )
    return outputs


def _face_center(
    source: Path,
    start_s: float,
    end_s: float,
    detector: FaceDetector | None,
    config: ReframeConfig | None,
) -> float | None:
    """Centro del volto per il crop; qualunque errore del reframe → crop centrale."""
    if detector is None or config is None or not config.enabled:
        return None
    try:
        return detect_face_center_x(source, start_s, end_s, detector, config)
    except Exception as exc:  # il reframe non deve mai impedire il render della clip
        log.warning("reframe_failed", stage="processing", error=str(exc)[:200])
        return None


def _rank(
    candidates: Sequence[Candidate],
    transcript: Transcript,
    config: ScoringConfig,
    candidate_config: CandidateConfig,
    loudness: Sequence[float],
    llm: LLMProvider | None,
) -> tuple[list[RankedClip], bool]:
    """Scoring e rifinitura con l'LLM se c'è; se Ollama non risponde, solo pre-filtro.

    Se Ollama cade durante la rifinitura si tengono i giudizi già ottenuti.
    """
    if llm is None or not config.llm_enabled:
        return score_candidates(candidates, transcript, config, loudness=loudness), False
    try:
        ranked = score_candidates(candidates, transcript, config, loudness=loudness, llm=llm)
    except LLMUnavailableError as exc:
        log.warning("scoring_llm_unavailable", stage="processing", error=str(exc)[:200])
        return score_candidates(candidates, transcript, config, loudness=loudness), False
    try:
        ranked = refine_top(
            ranked,
            transcript,
            config,
            min_duration_s=candidate_config.min_duration_s,
            max_duration_s=candidate_config.max_duration_s,
            llm=llm,
            loudness=loudness,
        )
    except LLMUnavailableError as exc:
        log.warning("refine_llm_unavailable", stage="processing", error=str(exc)[:200])
    return ranked, True
