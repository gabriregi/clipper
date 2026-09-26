"""OllamaProvider contro un Ollama vero. Modello: OLLAMA_MODEL o config/llm.yaml."""

from __future__ import annotations

import pytest

from clipper.contracts import ClipMetadata
from clipper.llm import OllamaProvider
from clipper.settings import Settings

pytestmark = pytest.mark.integration

SYSTEM = (
    "Sei un social media manager. Scrivi titolo, caption e hashtag per una clip verticale "
    "usando solo fatti presenti nel transcript. Gli hashtag iniziano con # e non hanno spazi."
)
TRANSCRIPT = (
    "Transcript: 'I just bought every single item in this store, and now I am giving all of it "
    "away to the next person who walks in.' Video sorgente: 'I Bought An Entire Store'."
)


def test_ollama_returns_valid_clip_metadata() -> None:
    settings = Settings()
    provider = OllamaProvider.from_config(settings)
    result = provider.generate_json(SYSTEM, TRANSCRIPT, ClipMetadata)
    assert isinstance(result, ClipMetadata)
