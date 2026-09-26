from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from clipper.api.app import create_app
from clipper.db.models import Base
from clipper.db.repository import upsert_source
from clipper.ingestion.pipeline import ENRICHMENT_STAGE
from clipper.queue.backoff import BackoffPolicy, Jitter
from clipper.queue.broker import JobQueue
from tests.unit.ingestion.test_websub import ATOM_ENTRY, ATOM_MULTI
from tests.unit.queue.fake_redis import FakeRedis

POLICY = BackoffPolicy(max_attempts=3, base_delay_s=1.0, max_delay_s=60.0, jitter=Jitter.NONE)


@dataclass
class Ctx:
    client: TestClient
    queue: JobQueue


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    # StaticPool + check_same_thread=False: TestClient guida l'app ASGI in un altro thread,
    # e un normale ":memory:" darebbe un DB vuoto e diverso in quel thread.
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(engine)
    with session_factory() as session, session.begin():
        upsert_source(session, "UCX6OQ3DkcsbYNE6H8uQQuVA")
        upsert_source(session, "UC1")
    queue = JobQueue(FakeRedis(), POLICY)
    app = create_app(session_factory=session_factory, queue=queue)
    with TestClient(app) as client:
        yield Ctx(client, queue)


def test_verify_challenge_get(ctx: Ctx) -> None:
    response = ctx.client.get(
        "/webhooks/youtube",
        params={"hub.mode": "subscribe", "hub.challenge": "abc123", "hub.topic": "t"},
    )
    assert response.status_code == 200
    assert response.text == "abc123"


def test_verify_missing_params_is_400(ctx: Ctx) -> None:
    assert ctx.client.get("/webhooks/youtube").status_code == 400


def test_post_notification_creates_video_and_enqueues(ctx: Ctx) -> None:
    response = ctx.client.post(
        "/webhooks/youtube",
        content=ATOM_ENTRY.encode(),
        headers={"content-type": "application/atom+xml"},
    )
    assert response.status_code == 204
    assert ctx.queue.pending_count(ENRICHMENT_STAGE) == 1


def test_post_same_notification_three_times_enqueues_once(ctx: Ctx) -> None:
    for _ in range(3):
        assert ctx.client.post("/webhooks/youtube", content=ATOM_ENTRY.encode()).status_code == 204
    assert ctx.queue.pending_count(ENRICHMENT_STAGE) == 1


def test_post_multi_entry_notification(ctx: Ctx) -> None:
    response = ctx.client.post("/webhooks/youtube", content=ATOM_MULTI.encode())
    assert response.status_code == 204
    assert ctx.queue.pending_count(ENRICHMENT_STAGE) == 2
