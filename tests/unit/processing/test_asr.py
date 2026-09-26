"""ASR senza modello: un finto WhisperModel restituisce segmenti programmati."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from clipper.contracts import ASRProvider, Transcript
from clipper.processing import asr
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


def test_config_gpu_profile_with_cpu_fallback() -> None:
    config = ASRConfig.from_config(ROOT / "config", has_cuda=True)
    assert (config.model, config.device, config.compute_type) == (
        "large-v3-turbo",
        "cuda",
        "float16",
    )
    assert config.fallback is not None
    assert (config.fallback.model, config.fallback.device) == ("distil-large-v3", "cpu")


def test_config_cpu_profile_without_gpu() -> None:
    config = ASRConfig.from_config(ROOT / "config", has_cuda=False)
    assert (config.model, config.device, config.compute_type) == ("distil-large-v3", "cpu", "int8")
    assert config.fallback is None


def test_config_reads_audio_extraction_format() -> None:
    """PLAN §4b.1: Whisper vuole 16 kHz mono; il formato sta in config, non hardcoded."""
    config = ASRConfig.from_config(ROOT / "config", has_cuda=False)
    assert (config.audio_sample_rate, config.audio_channels) == (16000, 1)


def test_gpu_load_failure_falls_back_to_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[str] = []

    def fake_load(config: ASRConfig) -> FakeWhisper:
        loaded.append(config.device)
        if config.device == "cuda":
            raise RuntimeError("CUDA driver version is insufficient")
        return FakeWhisper([Seg([W(" ok", 0.0, 0.1)])])

    monkeypatch.setattr(asr, "_load_model", fake_load)
    provider = FasterWhisperProvider(ASRConfig.from_config(ROOT / "config", has_cuda=True))
    assert provider.transcribe(Path("v.wav"), None).text == "ok"
    assert loaded == ["cuda", "cpu"]
    assert provider.config.device == "cpu"


def test_cpu_load_failure_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_load(config: ASRConfig) -> FakeWhisper:
        raise RuntimeError("modello non in cache")

    monkeypatch.setattr(asr, "_load_model", fake_load)
    provider = FasterWhisperProvider(ASRConfig.from_config(ROOT / "config", has_cuda=False))
    with pytest.raises(RuntimeError, match="cache"):
        provider.transcribe(Path("v.wav"), None)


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


def test_nvidia_dll_dirs(tmp_path: Path) -> None:
    for pkg in ("cublas", "cudnn"):
        (tmp_path / "nvidia" / pkg / "bin").mkdir(parents=True)
    (tmp_path / "nvidia" / "cudnn" / "include").mkdir()
    dirs = asr.nvidia_dll_dirs([tmp_path, tmp_path / "missing"])
    assert [d.parent.name for d in dirs] == ["cublas", "cudnn"]


def test_dll_registration_is_noop_outside_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asr.sys, "platform", "linux")
    assert asr.register_windows_cuda_dlls() == []
