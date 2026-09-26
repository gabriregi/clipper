from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from clipper.ingestion.websub import (
    AtomEntry,
    WebSubConfig,
    WebSubVerificationError,
    needs_renewal,
    parse_atom_notification,
    subscription_form,
    topic_url_for_channel,
    verify_challenge,
)

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)

ATOM_ENTRY = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
  <link rel="hub" href="https://pubsubhubbub.appspot.com"/>
  <title>YouTube video feed</title>
  <updated>2026-09-26T12:00:00+00:00</updated>
  <entry>
    <id>yt:video:dQw4w9WgXcQ</id>
    <yt:videoId>dQw4w9WgXcQ</yt:videoId>
    <yt:channelId>UCX6OQ3DkcsbYNE6H8uQQuVA</yt:channelId>
    <title>Video title</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=dQw4w9WgXcQ"/>
    <author><name>Channel</name></author>
    <published>2026-09-26T11:00:00+00:00</published>
    <updated>2026-09-26T12:00:00+00:00</updated>
  </entry>
</feed>
"""

ATOM_MULTI = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <yt:videoId>aaa</yt:videoId>
    <yt:channelId>UC1</yt:channelId>
    <title>A</title>
    <published>2026-09-26T10:00:00+00:00</published>
    <updated>2026-09-26T10:00:00+00:00</updated>
  </entry>
  <entry>
    <yt:videoId>bbb</yt:videoId>
    <yt:channelId>UC1</yt:channelId>
    <title>B</title>
    <published>2026-09-26T09:00:00+00:00</published>
    <updated>2026-09-26T09:00:00+00:00</updated>
  </entry>
</feed>
"""

ATOM_WITH_DELETED_ENTRY = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:at="http://purl.org/atompub/tombstones/1.0"
      xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
  <at:deleted-entry ref="yt:video:xyz" when="2026-09-26T12:00:00+00:00"/>
</feed>
"""


# --- parse_atom_notification -----------------------------------------------------


def test_parses_single_entry() -> None:
    entries = parse_atom_notification(ATOM_ENTRY.encode())
    assert entries == [
        AtomEntry(
            video_id="dQw4w9WgXcQ",
            channel_id="UCX6OQ3DkcsbYNE6H8uQQuVA",
            title="Video title",
            published=datetime(2026, 9, 26, 11, 0, tzinfo=UTC),
            updated=datetime(2026, 9, 26, 12, 0, tzinfo=UTC),
        )
    ]


def test_parses_multiple_entries_in_order() -> None:
    entries = parse_atom_notification(ATOM_MULTI.encode())
    assert [e.video_id for e in entries] == ["aaa", "bbb"]
    assert all(e.channel_id == "UC1" for e in entries)


def test_deleted_entries_are_ignored() -> None:
    assert parse_atom_notification(ATOM_WITH_DELETED_ENTRY.encode()) == []


def test_empty_feed_yields_no_entries() -> None:
    empty = b"<feed xmlns='http://www.w3.org/2005/Atom'></feed>"
    assert parse_atom_notification(empty) == []


def test_entry_without_video_id_is_skipped() -> None:
    xml = b"""<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
                     xmlns="http://www.w3.org/2005/Atom">
      <entry><yt:channelId>UC1</yt:channelId><title>no id</title></entry>
    </feed>"""
    assert parse_atom_notification(xml) == []


def test_rejects_billion_laughs() -> None:
    """defusedxml deve rifiutare l'espansione di entità: l'endpoint è pubblico su internet."""
    from defusedxml.common import EntitiesForbidden

    bomb = b"""<?xml version="1.0"?>
    <!DOCTYPE feed [
      <!ENTITY a "a">
      <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">
    ]>
    <feed xmlns="http://www.w3.org/2005/Atom"><title>&b;</title></feed>"""
    with pytest.raises(EntitiesForbidden):
        parse_atom_notification(bomb)


# --- verify_challenge --------------------------------------------------------------


@pytest.mark.parametrize("mode", ["subscribe", "unsubscribe"])
def test_verify_challenge_echoes_it(mode: str) -> None:
    params = {
        "hub.mode": mode,
        "hub.challenge": "abc123",
        "hub.topic": "t",
        "hub.lease_seconds": "10",
    }
    assert verify_challenge(params) == "abc123"


@pytest.mark.parametrize(
    "params",
    [
        {"hub.mode": "denied", "hub.challenge": "x"},
        {"hub.mode": "subscribe"},
        {"hub.challenge": "x"},
        {},
    ],
)
def test_verify_challenge_rejects_invalid(params: dict[str, str]) -> None:
    with pytest.raises(WebSubVerificationError):
        verify_challenge(params)


# --- topic_url_for_channel / subscription_form --------------------------------------


def test_topic_url() -> None:
    assert (
        topic_url_for_channel("UC1")
        == "https://www.youtube.com/xml/feeds/videos.xml?channel_id=UC1"
    )


def test_subscription_form_fields() -> None:
    config = WebSubConfig(hub_url="https://hub", lease_seconds=345600, renew_margin_s=43200)
    form = subscription_form("UC1", "https://cb/webhooks/youtube", config)
    assert form["hub.mode"] == "subscribe"
    assert form["hub.topic"] == topic_url_for_channel("UC1")
    assert form["hub.callback"] == "https://cb/webhooks/youtube"
    assert form["hub.lease_seconds"] == "345600"


def test_config_from_repo() -> None:
    config = WebSubConfig.from_config(ROOT / "config")
    assert config.hub_url == "https://pubsubhubbub.appspot.com/subscribe"
    assert config.lease_seconds == 345600
    assert config.renew_margin_s == 43200


# --- needs_renewal ------------------------------------------------------------------


def test_never_subscribed_needs_renewal() -> None:
    assert needs_renewal(None, None, NOW, 43200) is True


def test_fresh_subscription_does_not_need_renewal() -> None:
    assert needs_renewal(NOW, 345600, NOW, 43200) is False


def test_needs_renewal_within_margin_of_expiry() -> None:
    subscribed_at = NOW - timedelta(seconds=345600 - 43200 + 1)  # a 1s dentro il margine
    assert needs_renewal(subscribed_at, 345600, NOW, 43200) is True


def test_does_not_need_renewal_just_outside_margin() -> None:
    subscribed_at = NOW - timedelta(seconds=345600 - 43200 - 1)
    assert needs_renewal(subscribed_at, 345600, NOW, 43200) is False


def test_already_expired_needs_renewal() -> None:
    subscribed_at = NOW - timedelta(seconds=400000)
    assert needs_renewal(subscribed_at, 345600, NOW, 43200) is True
