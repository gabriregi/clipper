"""ASR con faster-whisper e timestamp per parola (PLAN §4b.2). Implementa `ASRProvider`.

`faster_whisper` è nell'extra `asr` ed è importato solo quando serve il modello vero.
Il `source_video_id` del transcript è lo stem del file audio (`<video_id>.wav`);
`transcribe_to_storage` lo imposta esplicitamente.
"""

from __future__ import annotations

import json
import os
import site
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import structlog

from clipper.contracts import ASRProvider, Storage, Transcript, Word
from clipper.settings import load_yaml_config
from clipper.storage.keys import ArtifactKind, artifact_key

TRANSCRIPT_NAME = "transcript.json"

log = structlog.get_logger(__name__)


class _WordLike(Protocol):
    word: str
    start: float
    end: float
    probability: float


class _SegmentLike(Protocol):
    @property
    def words(self) -> Iterable[_WordLike] | None: ...


class WhisperModelLike(Protocol):
    def transcribe(self, audio: str, **kwargs: Any) -> tuple[Iterable[Any], Any]: ...


def nvidia_dll_dirs(site_dirs: Iterable[Path]) -> list[Path]:
    """Cartelle `nvidia/*/bin` installate dall'extra `gpu` (cuBLAS, cuDNN)."""
    return sorted(d for base in site_dirs for d in (base / "nvidia").glob("*/bin") if d.is_dir())


def register_windows_cuda_dlls() -> list[Path]:
    """Su Windows le DLL dei pacchetti pip NVIDIA non sono nel percorso di ricerca: le si
    aggiunge prima di caricare CTranslate2. Altrove non fa nulla."""
    if sys.platform != "win32":
        return []
    dirs = nvidia_dll_dirs(Path(p) for p in site.getsitepackages())
    for d in dirs:
        os.add_dll_directory(str(d))
        os.environ["PATH"] = f"{d}{os.pathsep}{os.environ.get('PATH', '')}"
    return dirs


def cuda_available() -> bool:
    """True se CTranslate2 vede almeno una GPU CUDA (driver e runtime presenti)."""
    register_windows_cuda_dlls()
    try:
        import ctranslate2  # lazy: arriva con l'extra `asr`
    except ImportError:
        return False
    try:
        return int(ctranslate2.get_cuda_device_count()) > 0
    except RuntimeError:
        return False


@dataclass(frozen=True, slots=True)
class ASRConfig:
    model: str
    device: str
    compute_type: str
    beam_size: int
    vad_filter: bool
    language: str | None
    local_files_only: bool
    # Formato richiesto da Whisper per l'estrazione audio a monte (processing/audio.py).
    audio_sample_rate: int = 16000
    audio_channels: int = 1
    # Profilo CPU da usare se il modello non si carica sulla GPU.
    fallback: ASRConfig | None = None

    @classmethod
    def from_config(
        cls, config_dir: Path | None = None, *, has_cuda: bool | None = None
    ) -> ASRConfig:
        data = load_yaml_config("asr", config_dir)
        device = str(data["device"])
        if device == "auto":
            device = "cuda" if (cuda_available() if has_cuda is None else has_cuda) else "cpu"
        common: dict[str, Any] = {
            "beam_size": int(data["beam_size"]),
            "vad_filter": bool(data["vad_filter"]),
            "language": data.get("language"),
            "local_files_only": bool(data.get("local_files_only", False)),
            "audio_sample_rate": int(data["audio"]["sample_rate"]),
            "audio_channels": int(data["audio"]["channels"]),
        }

        def profile(name: str, fallback: ASRConfig | None = None) -> ASRConfig:
            p = data["profiles"][name]
            return cls(
                model=str(p["model"]),
                device=name,
                compute_type=str(p["compute_type"]),
                fallback=fallback,
                **common,
            )

        cpu = profile("cpu")
        return profile("cuda", fallback=cpu) if device == "cuda" else cpu


def words_from_segments(segments: Iterable[_SegmentLike]) -> list[Word]:
    """Converte le parole di faster-whisper nel contratto, garantendo tempi monotoni.

    Whisper a volte restituisce parole con start leggermente all'indietro o end < start:
    si riallineano al massimo visto finora invece di scartarle.
    """
    words: list[Word] = []
    last_start = 0.0
    for segment in segments:
        for w in segment.words or ():
            text = w.word.strip()
            if not text:
                continue
            start = max(float(w.start), last_start)
            end = max(float(w.end), start)
            confidence = min(max(float(w.probability), 0.0), 1.0)
            words.append(Word(word=text, start=start, end=end, confidence=confidence))
            last_start = start
    return words


def _load_model(config: ASRConfig) -> WhisperModelLike:
    if config.device == "cuda":
        register_windows_cuda_dlls()
    from faster_whisper import WhisperModel  # lazy: dipendenza pesante

    model: WhisperModelLike = WhisperModel(
        config.model,
        device=config.device,
        compute_type=config.compute_type,
        local_files_only=config.local_files_only,
    )
    return model


class FasterWhisperProvider:
    def __init__(self, config: ASRConfig, model: WhisperModelLike | None = None) -> None:
        self.config = config
        self._model = model

    def _load(self) -> WhisperModelLike:
        if self._model is None:
            try:
                self._model = _load_model(self.config)
            except (RuntimeError, ValueError, OSError) as exc:
                if self.config.fallback is None:
                    raise
                log.warning(
                    "asr_gpu_unavailable",
                    model=self.config.model,
                    fallback=self.config.fallback.model,
                    error=str(exc),
                )
                self.config = self.config.fallback
                self._model = _load_model(self.config)
        return self._model

    def transcribe(self, audio_path: Path, language: str | None) -> Transcript:
        segments, info = self._load().transcribe(
            str(audio_path),
            language=language or self.config.language,
            beam_size=self.config.beam_size,
            vad_filter=self.config.vad_filter,
            word_timestamps=True,
        )
        return Transcript(
            source_video_id=audio_path.stem,
            language=getattr(info, "language", None) or language or self.config.language,
            words=tuple(words_from_segments(segments)),
        )


def transcribe_to_storage(
    provider: ASRProvider,
    storage: Storage,
    audio_path: Path,
    *,
    video_id: str,
    version: str,
    language: str | None = None,
) -> tuple[Transcript, str]:
    """Trascrive e salva `transcript/{video_id}/{version}/transcript.json`."""
    transcript = provider.transcribe(audio_path, language).model_copy(
        update={"source_video_id": video_id}
    )
    key = artifact_key(ArtifactKind.TRANSCRIPT, video_id, version, TRANSCRIPT_NAME)
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / TRANSCRIPT_NAME
        local.write_text(
            json.dumps(transcript.model_dump(mode="json"), ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        storage.put(local, key)
    return transcript, key
