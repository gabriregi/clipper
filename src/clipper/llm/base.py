"""Base comune dei provider: validazione Pydantic e retry con l'errore nel prompt (PLAN §6)."""

from __future__ import annotations

from abc import ABC, abstractmethod

import structlog
from pydantic import BaseModel, ValidationError

from clipper.contracts.interfaces import ModelT

log = structlog.get_logger(__name__)

RETRY_TEMPLATE = (
    "{user}\n\n"
    "La tua risposta precedente non era valida.\n"
    "Risposta:\n{answer}\n"
    "Errori di validazione:\n{errors}\n"
    "Rispondi di nuovo con un solo oggetto JSON conforme allo schema, senza altro testo."
)
MAX_ECHOED_ANSWER_CHARS = 2000


class LLMError(RuntimeError):
    pass


class LLMUnavailableError(LLMError):
    """Errore transitorio del provider (rete, 5xx, timeout): il job va ritentato dalla coda."""


class LLMOutputError(LLMError):
    """Output non valido anche dopo tutti i retry: la clip va scartata (auto-reject)."""

    def __init__(self, schema: type[BaseModel], attempts: int, last_error: str) -> None:
        super().__init__(f"{schema.__name__} non valido dopo {attempts} tentativi: {last_error}")
        self.schema = schema
        self.attempts = attempts
        self.last_error = last_error


def retry_prompt(user: str, answer: str, error: ValidationError) -> str:
    return RETRY_TEMPLATE.format(
        user=user,
        answer=answer[:MAX_ECHOED_ANSWER_CHARS],
        errors=error.errors(include_url=False, include_input=False),
    )


class JSONProvider(ABC):
    """Implementa `LLMProvider.generate_json`; le sottoclassi forniscono solo `_complete`."""

    def __init__(self, max_retries: int) -> None:
        if max_retries < 0:
            raise ValueError("max_retries deve essere >= 0")
        self.max_retries = max_retries

    @abstractmethod
    def _complete(self, system: str, user: str, schema: type[BaseModel]) -> str:
        """Testo grezzo della risposta del modello."""

    def generate_json(self, system: str, user: str, schema: type[ModelT]) -> ModelT:
        prompt = user
        attempts = self.max_retries + 1
        last_error = ""
        for attempt in range(1, attempts + 1):
            answer = self._complete(system, prompt, schema)
            try:
                return schema.model_validate_json(answer)
            except ValidationError as exc:
                last_error = str(exc)
                log.warning(
                    "llm_invalid_output",
                    schema=schema.__name__,
                    attempt=attempt,
                    errors=exc.error_count(),
                )
                prompt = retry_prompt(user, answer, exc)
        raise LLMOutputError(schema, attempts, last_error)
