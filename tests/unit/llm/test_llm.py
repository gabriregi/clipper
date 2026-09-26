from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from pydantic import BaseModel, Field

from clipper.contracts import ClipMetadata, LLMProvider
from clipper.llm import (
    FakeProvider,
    LLMOutputError,
    LLMUnavailableError,
    OllamaProvider,
)
from clipper.llm.ollama import ollama_schema
from clipper.settings import Settings

ROOT = Path(__file__).resolve().parents[3]
CHAT = "http://ollama:11434/api/chat"

VALID_METADATA: dict[str, Any] = {
    "hook_text": "He gave away a million dollars",
    "titles": {"youtube": "a #Shorts", "tiktok": "b", "instagram": "c"},
    "captions": {"youtube": "a", "tiktok": "b", "instagram": "c"},
    "hashtags": {"broad": ["#MrBeast"], "niche": ["#Challenge"]},
    "claims": ["he gave away a million dollars"],
    "required_disclosures": [],
}


class Score(BaseModel):
    hook_strength: int = Field(ge=0, le=100)
    reason: str


def ollama(max_retries: int = 2) -> OllamaProvider:
    return OllamaProvider(
        "http://ollama:11434/",
        "qwen2.5:14b-instruct",
        max_retries=max_retries,
        timeout_s=5,
        options={"temperature": 0.2},
    )


def chat_reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"message": {"role": "assistant", "content": content}})


# --- OllamaProvider -------------------------------------------------------------


@respx.mock
def test_ollama_sends_schema_and_parses_reply() -> None:
    route = respx.post(CHAT).mock(return_value=chat_reply(json.dumps(VALID_METADATA)))
    provider: LLMProvider = ollama()
    result = provider.generate_json("sys", "transcript...", ClipMetadata)

    assert isinstance(result, ClipMetadata)
    assert result.hashtags.broad == ("#MrBeast",)
    body = json.loads(route.calls.last.request.content)
    assert body["model"] == "qwen2.5:14b-instruct"
    assert body["stream"] is False
    assert body["format"] == ollama_schema(ClipMetadata.model_json_schema())
    assert '"pattern"' not in json.dumps(body["format"])
    assert body["options"] == {"temperature": 0.2}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


@respx.mock
def test_ollama_retries_with_validation_error_in_prompt() -> None:
    route = respx.post(CHAT).mock(
        side_effect=[
            chat_reply('{"hook_strength": 150, "reason": "x"}'),
            chat_reply('{"hook_strength": 80, "reason": "forte"}'),
        ]
    )
    result = ollama().generate_json("sys", "clip", Score)
    assert result == Score(hook_strength=80, reason="forte")
    assert route.call_count == 2
    retry_user = json.loads(route.calls[1].request.content)["messages"][1]["content"]
    assert retry_user.startswith("clip")
    assert "hook_strength" in retry_user
    assert "less than or equal to 100" in retry_user


@respx.mock
def test_ollama_gives_up_after_max_retries() -> None:
    route = respx.post(CHAT).mock(return_value=chat_reply("non json"))
    with pytest.raises(LLMOutputError) as exc:
        ollama(max_retries=2).generate_json("sys", "clip", Score)
    assert route.call_count == 3
    assert exc.value.attempts == 3


@respx.mock
@pytest.mark.parametrize(
    "mock",
    [
        {"return_value": httpx.Response(503)},
        {"return_value": httpx.Response(404, json={"error": "model not found"})},
        {"side_effect": httpx.ConnectError("refused")},
    ],
)
def test_ollama_transient_errors(mock: dict[str, Any]) -> None:
    respx.post(CHAT).mock(**mock)
    with pytest.raises(LLMUnavailableError):
        ollama().generate_json("sys", "clip", Score)


def test_ollama_from_repo_config() -> None:
    settings = Settings(_env_file=None, ollama_url="http://h:1")  # type: ignore[call-arg]
    provider = OllamaProvider.from_config(settings, ROOT / "config")
    assert provider.model == "qwen3.6:35b-a3b-coding"
    assert provider.max_retries == 2
    assert provider.options["seed"] == 42
    assert provider.think is False
    assert provider.keep_alive == "30m"


@respx.mock
def test_ollama_sends_think_and_keep_alive_only_when_set() -> None:
    route = respx.post(CHAT).mock(return_value=chat_reply('{"hook_strength": 1, "reason": "x"}'))
    ollama().generate_json("s", "u", Score)
    assert "think" not in json.loads(route.calls.last.request.content)

    provider = OllamaProvider(
        "http://ollama:11434", "m", max_retries=0, timeout_s=5, think=False, keep_alive="30m"
    )
    provider.generate_json("s", "u", Score)
    body = json.loads(route.calls.last.request.content)
    assert body["think"] is False
    assert body["keep_alive"] == "30m"


@pytest.mark.parametrize(
    ("override", "expected"), [("gemma3:270m", "gemma3:270m"), ("", "qwen3.6:35b-a3b-coding")]
)
def test_ollama_model_override(override: str, expected: str) -> None:
    settings = Settings(_env_file=None, ollama_model=override)  # type: ignore[call-arg]
    assert OllamaProvider.from_config(settings, ROOT / "config").model == expected


def test_negative_retries_rejected() -> None:
    with pytest.raises(ValueError, match="max_retries"):
        ollama(max_retries=-1)


# --- FakeProvider ---------------------------------------------------------------


def test_fake_script_in_order_and_records_calls() -> None:
    fake = FakeProvider(
        script=[Score(hook_strength=1, reason="a"), {"hook_strength": 2, "reason": "b"}]
    )
    assert fake.generate_json("s", "u1", Score).hook_strength == 1
    assert fake.generate_json("s", "u2", Score).hook_strength == 2
    assert [c.user for c in fake.calls] == ["u1", "u2"]
    assert isinstance(fake, LLMProvider)


def test_fake_responder_is_deterministic() -> None:
    def responder(system: str, user: str, schema: type[BaseModel]) -> dict[str, object]:
        return {"hook_strength": len(user) % 101, "reason": "len"}

    a = FakeProvider(responder).generate_json("s", "stessa clip", Score)
    b = FakeProvider(responder).generate_json("s", "stessa clip", Score)
    assert a == b


def test_fake_goes_through_retry_loop() -> None:
    fake = FakeProvider(script=["{rotto", VALID_METADATA], max_retries=1)
    assert isinstance(fake.generate_json("s", "u", ClipMetadata), ClipMetadata)
    assert len(fake.calls) == 2
    assert "non era valida" in fake.calls[1].user


def test_fake_reject_after_retries() -> None:
    fake = FakeProvider(script=["x", "y", "z"], max_retries=2)
    with pytest.raises(LLMOutputError):
        fake.generate_json("s", "u", Score)


def test_fake_without_answer_fails_loudly() -> None:
    with pytest.raises(LookupError, match="Score"):
        FakeProvider().generate_json("s", "u", Score)


def test_ollama_schema_keeps_properties_named_pattern() -> None:
    schema = {"properties": {"pattern": {"type": "string", "pattern": "^a$"}}}
    assert ollama_schema(schema) == {"properties": {"pattern": {"type": "string"}}}
