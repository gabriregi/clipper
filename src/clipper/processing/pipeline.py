"""Orchestrazione del singolo video: audio -> ASR -> candidati -> scoring -> caption -> render.

Lo scoring (WP-10, ADR 0015) ordina i candidati e `select_non_overlapping` sceglie le
`max_clips` migliori senza sovrapposizioni; `clip_00` è la migliore. Senza reframe (crop
centrale, WP-13 lo sostituirà). È la pipeline dietro `clipper process <file>` (WP-11).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import structlog

from clipper.contracts import ASRProvider, Candidate, LLMProvider, Transcript
from clipper.llm.base import LLMUnavailableError
from clipper.processing.asr import ASRConfig, FasterWhisperProvider
from clipper.processing.audio import extract_audio
from clipper.processing.candidates import CandidateConfig, generate_candidates
from clipper.processing.captions import BrandConfig, write_ass
from clipper.processing.render import RenderConfig, render_clip
from clipper.processing.scoring import (
    REPORT_NAME,
    RankedClip,
    ScoringConfig,
    loudness_per_window,
    score_candidates,
    select_non_overlapping,
    write_report,
)

AUDIO_FILENAME = "audio.wav"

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
    max_clips: int = 3,
) -> list[Path]:
    """Produce fino a `max_clips` file MP4 in `out_dir`, dal migliore; restituisce i percorsi.

    Scrive anche `scores.json` con le clip scelte e il ranking. Se l'LLM non è
    raggiungibile si ripiega sul solo pre-filtro invece di fermarsi.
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
    ranked, llm_used = _rank(candidates, transcript, scoring_config, loudness, llm)
    chosen = select_non_overlapping(ranked, max_clips, scoring_config.min_gap_s)

    outputs: list[Path] = []
    for i, item in enumerate(chosen):
        candidate = item.candidate
        ass_path = write_ass(transcript, candidate, brand, out_dir / f"clip_{i:02d}.ass")
        output_path = out_dir / f"clip_{i:02d}.mp4"
        render_clip(
            ffmpeg_bin,
            source,
            output_path,
            start_s=candidate.start_ms / 1000,
            end_s=candidate.end_ms / 1000,
            ass_path=ass_path,
            config=render_config,
        )
        outputs.append(output_path)

    write_report(
        out_dir / REPORT_NAME,
        ranked,
        list(zip(chosen, outputs, strict=True)),
        llm_used=llm_used,
        top_n=scoring_config.report_top_n,
    )
    return outputs


def _rank(
    candidates: Sequence[Candidate],
    transcript: Transcript,
    config: ScoringConfig,
    loudness: Sequence[float],
    llm: LLMProvider | None,
) -> tuple[list[RankedClip], bool]:
    """Scoring con l'LLM se c'è; se Ollama non risponde, solo pre-filtro (con un warning)."""
    use_llm = llm is not None and config.llm_enabled
    if use_llm:
        try:
            return score_candidates(
                candidates, transcript, config, loudness=loudness, llm=llm
            ), True
        except LLMUnavailableError as exc:
            log.warning("scoring_llm_unavailable", stage="processing", error=str(exc)[:200])
    return score_candidates(candidates, transcript, config, loudness=loudness), False
