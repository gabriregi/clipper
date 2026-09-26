"""Orchestrazione del singolo video: audio -> ASR -> candidati -> caption -> render.

Senza reframe (crop centrale, WP-13 lo sostituirà) e senza scoring (WP-10): le prime
`max_clips` candidate nell'ordine prodotto da `generate_candidates` vengono renderizzate
così come sono. È la pipeline dietro `clipper process <file>` (PLAN §13.4, WP-11).
"""

from __future__ import annotations

from pathlib import Path

from clipper.contracts import ASRProvider
from clipper.processing.asr import ASRConfig, FasterWhisperProvider
from clipper.processing.audio import extract_audio
from clipper.processing.candidates import CandidateConfig, generate_candidates
from clipper.processing.captions import BrandConfig, write_ass
from clipper.processing.render import RenderConfig, render_clip

AUDIO_FILENAME = "audio.wav"


def process_video(
    source: Path,
    out_dir: Path,
    *,
    ffmpeg_bin: str,
    asr_config: ASRConfig,
    candidate_config: CandidateConfig,
    brand: BrandConfig,
    render_config: RenderConfig,
    asr_provider: ASRProvider | None = None,
    max_clips: int = 3,
) -> list[Path]:
    """Produce fino a `max_clips` file MP4 in `out_dir`; restituisce i loro percorsi."""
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

    candidates = generate_candidates(transcript, candidate_config)
    outputs: list[Path] = []
    for i, candidate in enumerate(candidates[:max_clips]):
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
    return outputs
