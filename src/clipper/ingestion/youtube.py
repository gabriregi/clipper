"""Client leggero per YouTube Data API v3 (solo `videos.list`, PLAN §3).

Niente `google-api-python-client`: è un client generato pesante per un'unica chiamata REST
con chiave API. `httpx` (già una dipendenza) e un parser JSON semplice bastano.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import httpx

# PnDTnHnMnS (ISO 8601 durata): i video di YouTube non superano i giorni, ma li gestiamo lo stesso.
_ISO8601_DURATION = re.compile(
    r"P(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?"
)


def parse_iso8601_duration(value: str) -> float:
    match = _ISO8601_DURATION.fullmatch(value)
    if not match or not any(match.groups()):
        raise ValueError(f"durata ISO 8601 non valida: {value!r}")
    parts = {k: int(v) if v else 0 for k, v in match.groupdict().items()}
    return float(
        parts["days"] * 86400 + parts["hours"] * 3600 + parts["minutes"] * 60 + parts["seconds"]
    )


@dataclass(frozen=True, slots=True)
class VideoDetails:
    video_id: str
    title: str
    duration_s: float
    is_live: bool


def _is_live(item: dict[str, object]) -> bool:
    snippet = item.get("snippet")
    if isinstance(snippet, dict) and snippet.get("liveBroadcastContent") == "live":
        return True
    live = item.get("liveStreamingDetails")
    if isinstance(live, dict):
        return "actualStartTime" in live and "actualEndTime" not in live
    return False


class YouTubeDataClient:
    def __init__(self, api_key: str, base_url: str, client: httpx.Client | None = None) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=10.0)

    def get_video_details(self, video_ids: Sequence[str]) -> dict[str, VideoDetails]:
        """1 unit per chiamata (PLAN §3), fino a 50 id per richiesta come da API."""
        if not video_ids:
            return {}
        response = self.client.get(
            f"{self.base_url}/videos",
            params={
                "part": "contentDetails,snippet,liveStreamingDetails",
                "id": ",".join(video_ids),
                "key": self.api_key,
            },
        )
        response.raise_for_status()
        result: dict[str, VideoDetails] = {}
        for item in response.json().get("items", []):
            video_id = item["id"]
            result[video_id] = VideoDetails(
                video_id=video_id,
                title=item["snippet"]["title"],
                duration_s=parse_iso8601_duration(item["contentDetails"]["duration"]),
                is_live=_is_live(item),
            )
        return result
