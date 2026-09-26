from __future__ import annotations

import httpx
import pytest
import respx

from clipper.ingestion.youtube import VideoDetails, YouTubeDataClient, parse_iso8601_duration

VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"


@pytest.mark.parametrize(
    ("value", "expected_s"),
    [
        ("PT10M30S", 630),
        ("PT1H2M3S", 3723),
        ("PT45S", 45),
        ("PT2H", 7200),
        ("P1DT1H", 90000),
        ("PT0S", 0),
    ],
)
def test_parse_iso8601_duration(value: str, expected_s: float) -> None:
    assert parse_iso8601_duration(value) == expected_s


@pytest.mark.parametrize("value", ["", "10:30", "PT", "not a duration"])
def test_parse_iso8601_duration_rejects_invalid(value: str) -> None:
    with pytest.raises(ValueError, match="durata"):
        parse_iso8601_duration(value)


def client() -> YouTubeDataClient:
    return YouTubeDataClient("fake-key", "https://www.googleapis.com/youtube/v3")


@respx.mock
def test_get_video_details_parses_duration_and_title() -> None:
    respx.get(VIDEOS_URL).respond(
        200,
        json={
            "items": [
                {
                    "id": "abc",
                    "snippet": {"title": "Hello", "liveBroadcastContent": "none"},
                    "contentDetails": {"duration": "PT12M5S"},
                }
            ]
        },
    )
    result = client().get_video_details(["abc"])
    assert result == {"abc": VideoDetails("abc", "Hello", 725.0, False)}


@respx.mock
def test_get_video_details_detects_live_from_snippet() -> None:
    respx.get(VIDEOS_URL).respond(
        200,
        json={
            "items": [
                {
                    "id": "live1",
                    "snippet": {"title": "Live now", "liveBroadcastContent": "live"},
                    "contentDetails": {"duration": "PT0S"},
                }
            ]
        },
    )
    assert client().get_video_details(["live1"])["live1"].is_live is True


@respx.mock
def test_get_video_details_detects_live_from_streaming_details() -> None:
    respx.get(VIDEOS_URL).respond(
        200,
        json={
            "items": [
                {
                    "id": "live2",
                    "snippet": {"title": "Streaming", "liveBroadcastContent": "none"},
                    "contentDetails": {"duration": "PT0S"},
                    "liveStreamingDetails": {"actualStartTime": "2026-09-26T10:00:00Z"},
                }
            ]
        },
    )
    assert client().get_video_details(["live2"])["live2"].is_live is True


@respx.mock
def test_ended_stream_is_not_live() -> None:
    respx.get(VIDEOS_URL).respond(
        200,
        json={
            "items": [
                {
                    "id": "ended",
                    "snippet": {"title": "Was live", "liveBroadcastContent": "none"},
                    "contentDetails": {"duration": "PT30M"},
                    "liveStreamingDetails": {
                        "actualStartTime": "2026-09-26T10:00:00Z",
                        "actualEndTime": "2026-09-26T10:30:00Z",
                    },
                }
            ]
        },
    )
    assert client().get_video_details(["ended"])["ended"].is_live is False


def test_empty_video_ids_returns_empty_without_a_request() -> None:
    with respx.mock:
        assert client().get_video_details([]) == {}


@respx.mock
def test_missing_video_is_absent_from_the_result() -> None:
    """L'API restituisce solo gli id esistenti: un video cancellato non compare."""
    respx.get(VIDEOS_URL).respond(200, json={"items": []})
    assert client().get_video_details(["gone"]) == {}


@respx.mock
def test_sends_api_key_and_ids() -> None:
    route = respx.get(VIDEOS_URL).respond(200, json={"items": []})
    client().get_video_details(["a", "b"])
    request = route.calls.last.request
    assert request.url.params["key"] == "fake-key"
    assert request.url.params["id"] == "a,b"
    assert "liveStreamingDetails" in request.url.params["part"]


@respx.mock
def test_raises_on_http_error() -> None:
    respx.get(VIDEOS_URL).respond(403, json={"error": "quota exceeded"})
    with pytest.raises(httpx.HTTPStatusError):
        client().get_video_details(["a"])
