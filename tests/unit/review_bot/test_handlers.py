from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from clipper.contracts import (
    Candidate,
    ClipState,
    IllegalTransitionError,
    ScoredClip,
    SourceVideo,
    SubScores,
)
from clipper.db.models import Base, ClipRow, Review
from clipper.db.repository import insert_clip, upsert_source, upsert_source_video
from clipper.review_bot.handlers import (
    ReviewConfig,
    UnknownActionError,
    apply_timeout_defaults,
    apply_title_edit,
    handle_callback,
    parse_callback_data,
    send_dlq_alert,
    send_review_request,
)
from tests.unit.review_bot.fake_client import FakeTelegramClient

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
CHAT_ID = 12345


def scored_clip(clip_id: str = "c1", score: float = 82) -> ScoredClip:
    return ScoredClip(
        clip_id=clip_id,
        source_video_id="vid1",
        candidate=Candidate(start_ms=0, end_ms=30_000, text="clip"),
        score=score,
        sub_scores=SubScores(),
        state=ClipState.SCORED,
    )


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as s:
        upsert_source(s, "UC1")
        upsert_source_video(s, SourceVideo(video_id="vid1", source_id="UC1", ingested_at=NOW))
        insert_clip(s, scored_clip())
        s.commit()
        yield s


@pytest.fixture
def client() -> FakeTelegramClient:
    return FakeTelegramClient()


def test_config_from_repo() -> None:
    config = ReviewConfig.from_config(ROOT / "config")
    assert config.timeout_s == 21600
    assert config.default_decision == "approve"


def test_config_rejects_bad_default_decision() -> None:
    with pytest.raises(ValueError, match="default_decision"):
        ReviewConfig(timeout_s=60, default_decision="maybe")


# --- parse_callback_data --------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "expected"), [("approve:c1", ("approve", "c1")), ("reject:c1", ("reject", "c1"))]
)
def test_parse_callback_data(data: str, expected: tuple[str, str]) -> None:
    assert parse_callback_data(data) == expected


@pytest.mark.parametrize("data", ["nocolon", ":c1", "approve:", ""])
def test_parse_callback_data_rejects_malformed(data: str) -> None:
    with pytest.raises(UnknownActionError):
        parse_callback_data(data)


# --- send_review_request ---------------------------------------------------------------


async def test_send_review_request_sends_card_and_transitions(
    session: Session, client: FakeTelegramClient
) -> None:
    message_id = await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()

    assert message_id == 1
    assert client.sent[0].chat_id == CHAT_ID
    assert "c1" in client.sent[0].text
    stored_clip = session.get(ClipRow, "c1")
    assert stored_clip.state == "IN_REVIEW"
    assert stored_clip.review_requested_at is not None


# --- handle_callback ---------------------------------------------------------------------


async def test_handle_callback_approve(session: Session, client: FakeTelegramClient) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()

    await handle_callback(
        client, session,
        callback_query_id="cbq1", chat_id=CHAT_ID, message_id=1,
        callback_data="approve:c1", reviewer="gio",
    )  # fmt: skip
    session.commit()

    assert session.get(ClipRow, "c1").state == "APPROVED"
    review = session.query(Review).filter_by(clip_id="c1").one()
    assert (review.decision, review.reviewer) == ("approve", "gio")
    assert client.answered_callbacks == [("cbq1", None)]
    assert "Approvata" in client.edited[-1].text


async def test_handle_callback_reject(session: Session, client: FakeTelegramClient) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()

    await handle_callback(
        client, session,
        callback_query_id="cbq1", chat_id=CHAT_ID, message_id=1,
        callback_data="reject:c1", reviewer="gio",
    )  # fmt: skip
    session.commit()

    assert session.get(ClipRow, "c1").state == "REJECTED"
    assert "Scartata" in client.edited[-1].text


async def test_handle_callback_edit_title_prompts_and_does_not_change_state(
    session: Session, client: FakeTelegramClient
) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()

    await handle_callback(
        client, session,
        callback_query_id="cbq1", chat_id=CHAT_ID, message_id=1,
        callback_data="edit_title:c1", reviewer="gio",
    )  # fmt: skip
    session.commit()

    assert session.get(ClipRow, "c1").state == "IN_REVIEW"  # ancora in attesa del testo
    review = session.query(Review).filter_by(clip_id="c1").one()
    assert review.decision == "edit_title"
    assert "c1" in client.edited[-1].text


async def test_handle_callback_unknown_action_raises(
    session: Session, client: FakeTelegramClient
) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()
    with pytest.raises(UnknownActionError):
        await handle_callback(
            client, session,
            callback_query_id="cbq1", chat_id=CHAT_ID, message_id=1,
            callback_data="snooze:c1", reviewer="gio",
        )  # fmt: skip


async def test_handle_callback_on_already_decided_clip_raises(
    session: Session, client: FakeTelegramClient
) -> None:
    """Un secondo tap (doppio click, callback duplicato) non deve corrompere lo stato."""
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()
    await handle_callback(
        client, session,
        callback_query_id="cbq1", chat_id=CHAT_ID, message_id=1,
        callback_data="approve:c1", reviewer="gio",
    )  # fmt: skip
    session.commit()
    with pytest.raises(IllegalTransitionError):
        await handle_callback(
            client, session,
            callback_query_id="cbq2", chat_id=CHAT_ID, message_id=1,
            callback_data="approve:c1", reviewer="gio",
        )  # fmt: skip


# --- apply_title_edit --------------------------------------------------------------------


async def test_apply_title_edit_records_note_and_approves(
    session: Session, client: FakeTelegramClient
) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()

    await apply_title_edit(
        client, session,
        chat_id=CHAT_ID, message_id=1, clip_id="c1",
        new_title="Il titolo giusto", reviewer="gio",
    )  # fmt: skip
    session.commit()

    assert session.get(ClipRow, "c1").state == "APPROVED"
    review = session.query(Review).filter_by(clip_id="c1").one()
    assert review.note == "Il titolo giusto"
    assert "Il titolo giusto" in client.edited[-1].text


# --- apply_timeout_defaults --------------------------------------------------------------


async def test_timeout_applies_default_decision_to_expired_reviews(
    session: Session, client: FakeTelegramClient
) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()
    config = ReviewConfig(timeout_s=3600, default_decision="approve")

    applied = await apply_timeout_defaults(
        client, session, CHAT_ID, config, now=NOW + timedelta(hours=2)
    )
    session.commit()

    assert applied == ["c1"]
    assert session.get(ClipRow, "c1").state == "APPROVED"
    review = session.query(Review).filter_by(clip_id="c1").one()
    assert review.decision == "timeout_default"
    assert client.sent[-1].chat_id == CHAT_ID
    assert "c1" in client.sent[-1].text


async def test_timeout_uses_reject_when_configured(
    session: Session, client: FakeTelegramClient
) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()
    config = ReviewConfig(timeout_s=3600, default_decision="reject")

    await apply_timeout_defaults(client, session, CHAT_ID, config, now=NOW + timedelta(hours=2))
    session.commit()

    assert session.get(ClipRow, "c1").state == "REJECTED"


async def test_timeout_does_not_touch_reviews_still_within_the_window(
    session: Session, client: FakeTelegramClient
) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()
    sent_before = len(client.sent)  # la card stessa, inviata sopra
    config = ReviewConfig(timeout_s=3600, default_decision="approve")

    applied = await apply_timeout_defaults(
        client, session, CHAT_ID, config, now=NOW + timedelta(minutes=30)
    )
    session.commit()

    assert applied == []
    assert session.get(ClipRow, "c1").state == "IN_REVIEW"
    assert len(client.sent) == sent_before  # nessuna notifica di timeout in più


async def test_timeout_ignores_clips_already_decided(
    session: Session, client: FakeTelegramClient
) -> None:
    await send_review_request(client, session, CHAT_ID, scored_clip(), now=NOW)
    session.commit()
    await handle_callback(
        client, session,
        callback_query_id="cbq1", chat_id=CHAT_ID, message_id=1,
        callback_data="approve:c1", reviewer="gio",
    )  # fmt: skip
    session.commit()

    config = ReviewConfig(timeout_s=1, default_decision="reject")
    applied = await apply_timeout_defaults(
        client, session, CHAT_ID, config, now=NOW + timedelta(days=1)
    )
    assert applied == []  # non è più IN_REVIEW: il timeout non lo tocca


# --- send_dlq_alert ------------------------------------------------------------------------


async def test_send_dlq_alert(client: FakeTelegramClient) -> None:
    await send_dlq_alert(client, CHAT_ID, "processing", "processing:abc", 5, "HTTP 500")
    assert client.sent[0].chat_id == CHAT_ID
    assert "processing:abc" in client.sent[0].text
