"""Implementazioni minime dei Protocol: verificano forma e tipi delle interfacce."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from clipper.contracts import (
    ASRProvider,
    LLMProvider,
    Platform,
    Publisher,
    PublishMode,
    PublishRequest,
    PublishResult,
    PublishStatus,
    Storage,
    Transcript,
)
from clipper.contracts.interfaces import ModelT


class EchoLLM:
    def generate_json(self, system: str, user: str, schema: type[ModelT]) -> ModelT:
        return schema.model_validate_json(user)


class SilentASR:
    def transcribe(self, audio_path: Path, language: str | None) -> Transcript:
        return Transcript(source_video_id=audio_path.stem, language=language, words=())


class DictStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def put(self, local: Path, key: str) -> str:
        self.blobs[key] = local.read_bytes()
        return key

    def get(self, key: str, local: Path) -> Path:
        local.write_bytes(self.blobs[key])
        return local

    def presigned_url(self, key: str, ttl_s: int) -> str:
        return f"memory://{key}?ttl={ttl_s}"


class DryRunPublisher:
    platform = Platform.YOUTUBE

    def publish(self, req: PublishRequest) -> PublishResult:
        return PublishResult(
            clip_id=req.clip_id,
            platform=req.platform,
            account_id=req.account_id,
            idempotency_key=req.idempotency_key,
            status=PublishStatus.DRY_RUN,
        )


class Greeting(BaseModel):
    text: str


def test_llm_provider_returns_schema_instance() -> None:
    llm: LLMProvider = EchoLLM()
    result = llm.generate_json("sys", '{"text": "ciao"}', Greeting)
    assert isinstance(llm, LLMProvider)
    assert result.text == "ciao"


def test_asr_provider(tmp_path: Path) -> None:
    asr: ASRProvider = SilentASR()
    assert isinstance(asr, ASRProvider)
    assert asr.transcribe(tmp_path / "vid.wav", "en").source_video_id == "vid"


def test_storage_roundtrip(tmp_path: Path) -> None:
    storage: Storage = DictStorage()
    src = tmp_path / "a.txt"
    src.write_bytes(b"x")
    key = storage.put(src, "stage/vid/v1/a.txt")
    assert storage.get(key, tmp_path / "b.txt").read_bytes() == b"x"
    assert isinstance(storage, Storage)


def test_publisher_protocol() -> None:
    publisher: Publisher = DryRunPublisher()
    assert isinstance(publisher, Publisher)
    req = PublishRequest(
        clip_id="c1",
        source_video_id="abc",
        platform=Platform.YOUTUBE,
        account_id="acc",
        publish_mode=PublishMode.API,
        video_key="k",
        title="t",
    )
    result = publisher.publish(req)
    assert result.idempotency_key == req.idempotency_key


def test_non_conforming_object_is_rejected() -> None:
    assert not isinstance(object(), Publisher)
    assert not isinstance(SilentASR(), Storage)
