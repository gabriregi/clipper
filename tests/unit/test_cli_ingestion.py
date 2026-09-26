"""Comandi `clipper ingestion *`: DB e Redis sostituiti da doppi in memoria, l'hub e YouTube
da `respx` — nessun servizio vero, nessuna rete (AGENTS.md).
"""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import parse_qs

import pytest
import respx
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from typer.testing import CliRunner

import clipper.db.engine as db_engine_module
import clipper.queue as queue_module
from clipper import cli
from clipper.db.models import Base, Source
from clipper.db.repository import record_websub_subscription, upsert_source
from tests.unit.ingestion.test_websub import ATOM_MULTI
from tests.unit.queue.fake_redis import FakeRedis

HUB_URL = "https://pubsubhubbub.appspot.com/subscribe"
RSS_URL = "https://www.youtube.com/xml/feeds/videos.xml?channel_id=UC1"


@pytest.fixture
def sqlite_engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr(db_engine_module, "make_engine", lambda url: engine)
    with sessionmaker(engine)() as session, session.begin():
        upsert_source(session, "UC1")
    return engine


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    redis = FakeRedis()
    monkeypatch.setattr(queue_module, "make_redis_client", lambda settings: redis)
    return redis


def source_row(engine: Engine, source_id: str = "UC1") -> Source | None:
    with sessionmaker(engine)() as session:
        return session.get(Source, source_id)


@respx.mock
def test_subscribe_records_lease(sqlite_engine: Engine) -> None:
    route = respx.post(HUB_URL).respond(202)
    result = CliRunner().invoke(cli.app, ["ingestion", "subscribe", "UC1"])
    assert result.exit_code == 0, result.output

    form = parse_qs(route.calls.last.request.content.decode())
    assert form["hub.mode"] == ["subscribe"]
    assert form["hub.topic"] == ["https://www.youtube.com/xml/feeds/videos.xml?channel_id=UC1"]
    assert form["hub.callback"] == ["http://localhost:8000/webhooks/youtube"]

    row = source_row(sqlite_engine)
    assert row is not None
    assert row.websub_lease_seconds == 345600
    assert row.websub_subscribed_at is not None


@respx.mock
def test_renew_subscribes_only_due_sources(sqlite_engine: Engine) -> None:
    route = respx.post(HUB_URL).respond(202)
    with sessionmaker(sqlite_engine)() as session, session.begin():
        upsert_source(session, "UC2")
        record_websub_subscription(session, "UC2", datetime.now(UTC), lease_seconds=345600)

    result = CliRunner().invoke(cli.app, ["ingestion", "renew"])
    assert result.exit_code == 0, result.output
    assert "rinnovato UC1" in result.output
    assert "UC2" not in result.output
    assert route.call_count == 1  # solo UC1, mai sottoscritto


def test_renew_with_nothing_due(sqlite_engine: Engine) -> None:
    with sessionmaker(sqlite_engine)() as session, session.begin():
        record_websub_subscription(session, "UC1", datetime.now(UTC), lease_seconds=345600)

    result = CliRunner().invoke(cli.app, ["ingestion", "renew"])
    assert result.exit_code == 0
    assert "nessuna sorgente da rinnovare" in result.output


@respx.mock
def test_poll_rss_ingests_new_videos(sqlite_engine: Engine, fake_redis: FakeRedis) -> None:
    respx.get(RSS_URL).respond(200, content=ATOM_MULTI.encode())
    result = CliRunner().invoke(cli.app, ["ingestion", "poll-rss", "UC1"])
    assert result.exit_code == 0, result.output
    assert "2 video nel feed, 2 nuovi" in result.output


@respx.mock
def test_poll_rss_is_idempotent_across_runs(sqlite_engine: Engine, fake_redis: FakeRedis) -> None:
    respx.get(RSS_URL).respond(200, content=ATOM_MULTI.encode())
    runner = CliRunner()
    runner.invoke(cli.app, ["ingestion", "poll-rss", "UC1"])
    second = runner.invoke(cli.app, ["ingestion", "poll-rss", "UC1"])
    assert "2 video nel feed, 0 nuovi" in second.output
