"""ASR vero su parlato TTS. Richiede il modello già in cache (nessun download nel test).

Modello: ASR_TEST_MODEL (default `base.en`). Per scaricarlo una volta:
    uv run python -c "from faster_whisper import download_model; download_model('base.en')"
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import jiwer
import pytest

from clipper.processing.asr import ASRConfig, FasterWhisperProvider

pytestmark = pytest.mark.integration

MAX_WER = 0.15  # criterio di accettazione di WP-08


@pytest.fixture(scope="module")
def provider() -> FasterWhisperProvider:
    pytest.importorskip("faster_whisper")
    config = replace(
        ASRConfig.from_config(Path(__file__).resolve().parents[2] / "config", has_cuda=False),
        model=os.environ.get("ASR_TEST_MODEL", "base.en"),
        device="cpu",
        compute_type="int8",
        local_files_only=True,
    )
    p = FasterWhisperProvider(config)
    try:
        p._load()
    except Exception as exc:  # modello non in cache
        pytest.skip(f"modello ASR non disponibile offline: {exc}")
    return p


def test_wer_on_tts_fixture(provider: FasterWhisperProvider, fixtures_dir: Path) -> None:
    transcript = provider.transcribe(fixtures_dir / "speech.wav", "en")
    reference = (fixtures_dir / "speech.txt").read_text(encoding="utf-8")
    transform = jiwer.Compose(
        [
            jiwer.ToLowerCase(),
            jiwer.RemovePunctuation(),
            jiwer.RemoveMultipleSpaces(),
            jiwer.Strip(),
            jiwer.ReduceToListOfListOfWords(),
        ]
    )
    wer = jiwer.wer(
        reference,
        transcript.text,
        reference_transform=transform,
        hypothesis_transform=transform,
    )
    assert wer < MAX_WER, f"WER {wer:.2%}: {transcript.text!r}"

    starts = [w.start for w in transcript.words]
    assert starts == sorted(starts)
    assert all(w.end >= w.start for w in transcript.words)
    assert transcript.words[-1].end <= 60
