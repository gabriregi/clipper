"""Provider finto e deterministico per i test: nessuna rete, risposte programmate."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from pydantic import BaseModel

from clipper.llm.base import JSONProvider

Response = BaseModel | dict[str, object] | str
Responder = Callable[[str, str, type[BaseModel]], Response]


@dataclass(frozen=True, slots=True)
class FakeCall:
    system: str
    user: str
    schema: type[BaseModel]


def _to_text(response: Response) -> str:
    if isinstance(response, BaseModel):
        return response.model_dump_json()
    if isinstance(response, dict):
        return json.dumps(response)
    return response  # stringa grezza: utile per simulare output non valido


class FakeProvider(JSONProvider):
    """Risponde con `responder(system, user, schema)` oppure, in ordine, con `script`.

    Passa dallo stesso ciclo di validazione e retry di `OllamaProvider`, e registra ogni
    chiamata in `calls` (per verificare, ad esempio, che non si superino K chiamate).
    """

    def __init__(
        self,
        responder: Responder | None = None,
        *,
        script: Iterable[Response] = (),
        max_retries: int = 2,
    ) -> None:
        super().__init__(max_retries)
        self.responder = responder
        self.script: deque[Response] = deque(script)
        self.calls: list[FakeCall] = []

    def _complete(self, system: str, user: str, schema: type[BaseModel]) -> str:
        self.calls.append(FakeCall(system, user, schema))
        if self.script:
            return _to_text(self.script.popleft())
        if self.responder is not None:
            return _to_text(self.responder(system, user, schema))
        raise LookupError(f"FakeProvider senza risposta per {schema.__name__}")
