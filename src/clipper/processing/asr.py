"""ASR con faster-whisper e timestamp per parola (PLAN §4b.2). Implementa `ASRProvider`.

`faster_whisper` è nell'extra `asr` ed è importato solo quando serve il modello vero.
Il `source_video_id` del transcript è lo stem del file audio (`<video_id>.wav`);
`transcribe_to_storage` lo imposta esplicitamente.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from clipper.contracts import ASRProvider, Storage, Transcript, Word
from clipper.settings import load_yaml_config
from clipper.storage.keys import ArtifactKind, artifact_key

TRANSCRIPT_NAME = "transcript.json"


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


@dataclass(frozen=True, slots=True)
class ASRConfig:
    model: str
    device: str
    compute_type: str
    beam_size: int
    vad_filter: bool
    language: str | None
    local_files_only: bool

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> ASRConfig:
        data = load_yaml_config("asr", config_dir)
        return cls(
            model=str(data["model"]),
            device=str(data["device"]),
            compute_type=str(data["compute_type"]),
            beam_size=int(data["beam_size"]),
            vad_filter=bool(data["vad_filter"]),
            language=data.get("language"),
            local_files_only=bool(data.get("local_files_only", False)),
        )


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


class FasterWhisperProvider:
    def __init__(self, config: ASRConfig, model: WhisperModelLike | None = None) -> None:
        self.config = config
        self._model = model

    def _load(self) -> WhisperModelLike:
        if self._model is None:
            from faster_whisper import WhisperModel  # lazy: dipendenza pesante

            self._model = WhisperModel(
                self.config.model,
                device=self.config.device,
                compute_type=self.config.compute_type,
                local_files_only=self.config.local_files_only,
            )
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
