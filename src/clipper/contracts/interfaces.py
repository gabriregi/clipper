"""Interfacce dei provider sostituibili (PLAN §1, §13.3)."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from clipper.contracts.models import Platform, PublishRequest, PublishResult, Transcript

ModelT = TypeVar("ModelT", bound=BaseModel)


@runtime_checkable
class LLMProvider(Protocol):
    def generate_json(self, system: str, user: str, schema: type[ModelT]) -> ModelT:
        """Restituisce un'istanza valida di `schema` o solleva."""
        ...


@runtime_checkable
class ASRProvider(Protocol):
    def transcribe(self, audio_path: Path, language: str | None) -> Transcript: ...


@runtime_checkable
class Storage(Protocol):
    def put(self, local: Path, key: str) -> str: ...

    def get(self, key: str, local: Path) -> Path: ...

    def presigned_url(self, key: str, ttl_s: int) -> str: ...


@runtime_checkable
class Publisher(Protocol):
    platform: Platform

    def publish(self, req: PublishRequest) -> PublishResult:
        """Idempotente su `req.idempotency_key`; con `req.dry_run` nessuna scrittura in rete."""
        ...
