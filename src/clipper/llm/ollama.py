"""Provider Ollama locale con output strutturato (`format` = JSON schema)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from clipper.llm.base import JSONProvider, LLMUnavailableError
from clipper.settings import Settings, load_yaml_config

# Keyword JSON-schema che la grammatica di Ollama non supporta (`pattern` → HTTP 500
# "failed to load model vocabulary required for format"). Si tolgono solo dallo schema
# inviato: la validazione Pydantic lato nostro le applica comunque, con i retry.
UNSUPPORTED_SCHEMA_KEYS = frozenset({"pattern"})


def ollama_schema(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            k: ollama_schema(v)
            for k, v in node.items()
            if not (k in UNSUPPORTED_SCHEMA_KEYS and isinstance(v, str))
        }
    if isinstance(node, list):
        return [ollama_schema(v) for v in node]
    return node


class OllamaProvider(JSONProvider):
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        max_retries: int,
        timeout_s: float,
        options: dict[str, Any] | None = None,
        think: bool | None = None,
        keep_alive: str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(max_retries)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.options = dict(options or {})
        self.think = think
        self.keep_alive = keep_alive
        self.client = client or httpx.Client(timeout=timeout_s)

    @classmethod
    def from_config(cls, settings: Settings, config_dir: Path | None = None) -> OllamaProvider:
        config = load_yaml_config("llm", config_dir or settings.config_dir)
        return cls(
            settings.ollama_url,
            settings.ollama_model or config["model"],
            max_retries=int(config["max_retries"]),
            timeout_s=float(config["timeout_s"]),
            options=config.get("options"),
            think=config.get("think"),
            keep_alive=config.get("keep_alive"),
        )

    def is_ready(self, timeout_s: float = 5.0) -> bool:
        """Vero se Ollama risponde e il modello configurato è scaricato (`/api/tags`)."""
        try:
            response = self.client.get(f"{self.base_url}/api/tags", timeout=timeout_s)
            response.raise_for_status()
            models = response.json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return False
        names = {m.get("name") for m in models} | {m.get("model") for m in models}
        return self.model in names or f"{self.model}:latest" in names

    def _complete(self, system: str, user: str, schema: type[BaseModel]) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": ollama_schema(schema.model_json_schema()),
            "stream": False,
            "options": self.options,
        }
        if self.think is not None:
            payload["think"] = self.think
        if self.keep_alive is not None:
            payload["keep_alive"] = self.keep_alive
        try:
            response = self.client.post(f"{self.base_url}/api/chat", json=payload)
        except httpx.TransportError as exc:
            raise LLMUnavailableError(f"Ollama irraggiungibile: {exc}") from exc
        if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
            raise LLMUnavailableError(
                f"Ollama ha risposto {response.status_code}: {response.text[:200]}"
            )
        if response.status_code == httpx.codes.NOT_FOUND:
            raise LLMUnavailableError(
                f"modello {self.model!r} non trovato: `ollama pull {self.model}`"
            )
        response.raise_for_status()
        content: str = response.json()["message"]["content"]
        return content
