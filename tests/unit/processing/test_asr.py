"""ASR senza modello: un finto WhisperModel restituisce segmenti programmati."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from clipper.contracts import ASRProvider, Transcript
from clipper.processing.asr import (
    ASRConfig,
    FasterWhisperProvider,
    transcribe_to_storage,
    words_from_segments,
)

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ASRConfig(
    model="tiny",
    device="cpu",
    compute_type="int8",
    beam_size=5,
    vad_filter=True,
    language="en",
    local_files_only=True,
)


@dataclass
class W:
    word: str
    start: float
    end: float
    probability: float = 0.9


@dataclass
class Seg:
    words: list[W] | None


@dataclass
class Info:
    language: str = "en"


@dataclass
class FakeWhisper:
    segments: list[Seg]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def transcribe(self, audio: str, **kwargs: Any) -> tuple[Iterable[Seg], Info]:
        self.calls.append({"audio": audio, **kwargs})
        return iter(self.segments), Info()


def test_config_from_repo() -> None:
    config = ASRConfig.from_config(ROOT / "config")
    assert config.model == "distil-large-v3"
    assert config.compute_type == "int8"


def test_words_are_stripped_and_monotonic() -> None:
    words = words_from_segments(
        [
            Seg([W(" Hello", 0.0, 0.5), W(" ", 0.5, 0.5), W(" world", 0.4, 0.3)]),
            Seg(None),
            Seg([W(" again", 1.0, 1.4, probability=1.2)]),
        ]
    )
    assert [w.word for w in words] == ["Hello", "world", "again"]
    starts = [w.start for w in words]
    assert starts == sorted(starts)
    assert all(w.end >= w.start for w in words)
    assert words[-1].confidence == 1.0


def test_provider_requests_word_timestamps(tmp_path: Path) -> None:
    model = FakeWhisper([Seg([W(" Hi", 0.0, 0.2), W(" there", 0.2, 0.5)])])
    provider: ASRProvider = FasterWhisperProvider(CONFIG, model=model)
    transcript = provider.transcribe(tmp_path / "vid42.wav", None)

    assert transcript.source_video_id == "vid42"
    assert transcript.text == "Hi there"
    assert transcript.language == "en"
    call = model.calls[0]
    assert call["word_timestamps"] is True
    assert call["language"] == "en"
    assert call["beam_size"] == 5
    assert call["vad_filter"] is True


class MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def put(self, local: Path, key: str) -> str:
        data = local.read_bytes()
        if key in self.blobs and self.blobs[key] != data:
            raise RuntimeError("conflitto")
        self.blobs[key] = data
        return key

    def get(self, key: str, local: Path) -> Path:
        local.write_bytes(self.blobs[key])
        return local

    def presigned_url(self, key: str, ttl_s: int) -> str:
        return key


def test_transcribe_to_storage_is_versioned_and_rerunnable(tmp_path: Path) -> None:
    provider = FasterWhisperProvider(CONFIG, model=FakeWhisper([Seg([W(" Hi", 0.0, 0.2)])]))
    storage = MemoryStorage()
    audio = tmp_path / "audio.wav"

    transcript, key = transcribe_to_storage(provider, storage, audio, video_id="vid1", version="v1")
    assert key == "transcript/vid1/v1/transcript.json"
    stored = Transcript.model_validate(json.loads(storage.blobs[key]))
    assert stored == transcript
    assert stored.source_video_id == "vid1"

    # Rieseguire lo stesso job produce byte identici: nessun conflitto sullo storage.
    provider2 = FasterWhisperProvider(CONFIG, model=FakeWhisper([Seg([W(" Hi", 0.0, 0.2)])]))
    transcribe_to_storage(provider2, storage, audio, video_id="vid1", version="v1")
