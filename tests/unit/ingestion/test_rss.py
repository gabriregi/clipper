from __future__ import annotations

import httpx
import pytest
import respx

from clipper.ingestion.rss import poll_channel_feed
from tests.unit.ingestion.test_websub import ATOM_MULTI

FEED_URL = "https://www.youtube.com/xml/feeds/videos.xml?channel_id=UC1"


@respx.mock
def test_poll_channel_feed_parses_entries() -> None:
    respx.get(FEED_URL).respond(200, content=ATOM_MULTI.encode())
    with httpx.Client() as client:
        entries = poll_channel_feed(client, "UC1")
    assert [e.video_id for e in entries] == ["aaa", "bbb"]


@respx.mock
def test_poll_channel_feed_raises_on_http_error() -> None:
    respx.get(FEED_URL).respond(404)
    with httpx.Client() as client, pytest.raises(httpx.HTTPStatusError):
        poll_channel_feed(client, "UC1")
