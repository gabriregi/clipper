"""Publisher Instagram con HTTP finto (`respx`): nessuna chiamata vera (AGENTS.md)."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx

from clipper.contracts import Platform, PublishMode, PublishRequest, PublishStatus
from clipper.publishing import InstagramAuthError, InstagramPublisher, InstagramTokenStore
from clipper.publishing.tokens import InstagramToken
from tests.unit.publishing.helpers import CONFIG, MONDAY_8

IG = CONFIG.instagram
BASE = IG.base_url
UPLOAD = "https://rupload.facebook.com/ig-api-upload/v23.0/17890"


@pytest.fixture
def store(tmp_path: Path) -> InstagramTokenStore:
    s = InstagramTokenStore(tmp_path / "instagram.json", IG)
    s.save(
        InstagramToken(
            access_token="TOKEN",
            user_id="1784",
            username="fratm",
            obtained_at=MONDAY_8 - timedelta(days=5),
            expires_at=MONDAY_8 + timedelta(days=55),
        )
    )
    return s


def request(tmp_path: Path, dry_run: bool = False) -> PublishRequest:
    video = tmp_path / "clip_00.mp4"
    video.write_bytes(b"video-bytes")
    return PublishRequest(
        clip_id="clip_00",
        source_video_id="TEST1__abcd",
        platform=Platform.INSTAGRAM,
        account_id="main",
        publish_mode=PublishMode.API,
        video_key=str(video),
        title="I built a desk",
        caption="This desk charges your phone anywhere.\n\n#desksetup #tech",
        dry_run=dry_run,
    )


def publisher(store: InstagramTokenStore, sleeps: list[float] | None = None) -> InstagramPublisher:
    log = sleeps if sleeps is not None else []
    return InstagramPublisher(IG, store, httpx.Client(), sleep=log.append, clock=lambda: MONDAY_8)


@respx.mock
def test_publishes_a_reel_with_resumable_upload(tmp_path: Path, store: InstagramTokenStore) -> None:
    create = respx.post(f"{BASE}/1784/media").mock(
        return_value=httpx.Response(200, json={"id": "17890", "uri": UPLOAD})
    )
    upload = respx.post(UPLOAD).mock(return_value=httpx.Response(200, json={"success": True}))
    status = respx.get(f"{BASE}/17890").mock(
        side_effect=[
            httpx.Response(200, json={"status_code": "IN_PROGRESS"}),
            httpx.Response(200, json={"status_code": "FINISHED"}),
        ]
    )
    publish = respx.post(f"{BASE}/1784/media_publish").mock(
        return_value=httpx.Response(200, json={"id": "9001"})
    )
    respx.get(f"{BASE}/9001").mock(
        return_value=httpx.Response(200, json={"permalink": "https://www.instagram.com/reel/X/"})
    )
    sleeps: list[float] = []

    result = publisher(store, sleeps).publish(request(tmp_path))

    assert result.status is PublishStatus.PUBLISHED
    assert result.platform_post_id == "9001"
    assert result.permalink == "https://www.instagram.com/reel/X/"
    form = dict(httpx.QueryParams(create.calls[0].request.content.decode()))
    assert form["media_type"] == "REELS"
    assert form["upload_type"] == "resumable"
    assert form["caption"].startswith("This desk charges")
    assert form["share_to_feed"] == "true"
    sent = upload.calls[0].request
    assert sent.headers["Authorization"] == "OAuth TOKEN"
    assert sent.headers["offset"] == "0"
    assert sent.headers["file_size"] == str(len(b"video-bytes"))
    assert sent.content == b"video-bytes"
    assert status.call_count == 2
    assert sleeps == [IG.poll_interval_s]
    assert (
        dict(httpx.QueryParams(publish.calls[0].request.content.decode()))["creation_id"] == "17890"
    )


@respx.mock
def test_dry_run_makes_no_network_calls(tmp_path: Path, store: InstagramTokenStore) -> None:
    result = publisher(store).publish(request(tmp_path, dry_run=True))
    assert result.status is PublishStatus.DRY_RUN
    assert respx.calls.call_count == 0


@respx.mock
def test_processing_error_is_a_failure(tmp_path: Path, store: InstagramTokenStore) -> None:
    respx.post(f"{BASE}/1784/media").mock(return_value=httpx.Response(200, json={"id": "17890"}))
    respx.post(UPLOAD).mock(return_value=httpx.Response(200, json={"success": True}))
    respx.get(f"{BASE}/17890").mock(
        return_value=httpx.Response(200, json={"status_code": "ERROR", "status": "bad codec"})
    )
    publish = respx.post(f"{BASE}/1784/media_publish")

    result = publisher(store).publish(request(tmp_path))

    assert result.status is PublishStatus.FAILED
    assert "bad codec" in (result.error or "")
    assert not publish.called


@respx.mock
def test_meta_error_message_is_reported(tmp_path: Path, store: InstagramTokenStore) -> None:
    respx.post(f"{BASE}/1784/media").mock(
        return_value=httpx.Response(
            400, json={"error": {"message": "Application does not have permission"}}
        )
    )
    result = publisher(store).publish(request(tmp_path))
    assert result.status is PublishStatus.FAILED
    assert "creazione del container: HTTP 400: Application does not have permission" in (
        result.error or ""
    )


@respx.mock
def test_gives_up_when_processing_takes_too_long(
    tmp_path: Path, store: InstagramTokenStore
) -> None:
    respx.post(f"{BASE}/1784/media").mock(return_value=httpx.Response(200, json={"id": "17890"}))
    respx.post(UPLOAD).mock(return_value=httpx.Response(200, json={"success": True}))
    respx.get(f"{BASE}/17890").mock(
        return_value=httpx.Response(200, json={"status_code": "IN_PROGRESS"})
    )
    result = publisher(store).publish(request(tmp_path))
    assert result.status is PublishStatus.FAILED
    assert "ancora in elaborazione" in (result.error or "")


def test_missing_token_is_a_clear_failure(tmp_path: Path) -> None:
    empty = InstagramTokenStore(tmp_path / "none.json", IG)
    result = publisher(empty).publish(request(tmp_path))
    assert result.status is PublishStatus.FAILED
    assert "clipper auth instagram" in (result.error or "")


# --- token ---------------------------------------------------------------------------


@respx.mock
def test_register_checks_the_token(tmp_path: Path) -> None:
    me = respx.get(f"{BASE}/me").mock(
        return_value=httpx.Response(200, json={"user_id": "1784", "username": "fratm"})
    )
    store = InstagramTokenStore(tmp_path / "t.json", IG, httpx.Client())
    token = store.register("TOKEN", MONDAY_8)
    assert (token.user_id, token.username) == ("1784", "fratm")
    assert token.expires_at == MONDAY_8 + timedelta(days=60)
    assert me.calls[0].request.url.params["access_token"] == "TOKEN"
    assert json.loads((tmp_path / "t.json").read_text())["user_id"] == "1784"


@respx.mock
def test_register_rejects_a_bad_token(tmp_path: Path) -> None:
    respx.get(f"{BASE}/me").mock(
        return_value=httpx.Response(400, json={"error": {"message": "Invalid OAuth access token"}})
    )
    store = InstagramTokenStore(tmp_path / "t.json", IG, httpx.Client())
    with pytest.raises(InstagramAuthError, match="Invalid OAuth"):
        store.register("BAD", MONDAY_8)
    assert not (tmp_path / "t.json").exists()


@respx.mock
def test_token_refreshed_before_expiry(store: InstagramTokenStore) -> None:
    refresh = respx.get("https://graph.instagram.com/refresh_access_token").mock(
        return_value=httpx.Response(
            200, json={"access_token": "NEW", "token_type": "bearer", "expires_in": 5184000}
        )
    )
    store.client = httpx.Client()
    later = MONDAY_8 + timedelta(days=50)  # ne mancano 5 < 10
    token = store.valid(later)
    assert token.access_token == "NEW"
    assert token.expires_at == later + timedelta(days=60)
    assert refresh.calls[0].request.url.params["grant_type"] == "ig_refresh_token"
    assert store.load().access_token == "NEW"
    assert store.valid(later).access_token == "NEW"  # rinnovato: niente seconda chiamata
    assert refresh.call_count == 1


def test_expired_token_is_an_error(store: InstagramTokenStore) -> None:
    with pytest.raises(InstagramAuthError, match="scaduto"):
        store.valid(MONDAY_8 + timedelta(days=56))
