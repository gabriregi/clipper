"""Pubblicazione di Reels con l'Instagram API (login Instagram), upload diretto dal PC.

Flusso (ADR 0024), senza URL pubblico del video: container `media_type=REELS,
upload_type=resumable` → upload dei byte su rupload.facebook.com → attesa che Instagram
finisca l'elaborazione (`status_code=FINISHED`) → `media_publish` → permalink.
Con `req.dry_run` nessuna chiamata di rete.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import structlog

from clipper.contracts import Platform, PublishRequest, PublishResult, PublishStatus
from clipper.publishing.config import InstagramConfig
from clipper.publishing.tokens import InstagramAuthError, InstagramTokenStore, graph_error

RUPLOAD_URL = "https://rupload.facebook.com/ig-api-upload/{version}/{container_id}"
# Limite di Meta per i Reels caricati via API.
MAX_FILE_BYTES = 100 * 1024 * 1024

log = structlog.get_logger(__name__)


class InstagramPublishError(RuntimeError):
    pass


class InstagramPublisher:
    platform = Platform.INSTAGRAM

    def __init__(
        self,
        config: InstagramConfig,
        tokens: InstagramTokenStore,
        client: httpx.Client | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.config = config
        self.tokens = tokens
        self.client = client or httpx.Client(timeout=httpx.Timeout(60.0, read=300.0))
        self.sleep = sleep
        self.clock = clock

    def publish(self, req: PublishRequest) -> PublishResult:
        if req.dry_run:
            log.info(
                "instagram_dry_run",
                clip_id=req.clip_id,
                idempotency_key=req.idempotency_key,
                video=req.video_key,
            )
            return self._result(req, PublishStatus.DRY_RUN)
        try:
            media_id, permalink = self._publish(req)
        except (InstagramPublishError, InstagramAuthError, httpx.HTTPError, OSError) as exc:
            log.warning(
                "instagram_publish_failed",
                clip_id=req.clip_id,
                idempotency_key=req.idempotency_key,
                error=str(exc)[:300],
            )
            return self._result(req, PublishStatus.FAILED, error=str(exc)[:500] or "errore")
        return self._result(
            req,
            PublishStatus.PUBLISHED,
            platform_post_id=media_id,
            permalink=permalink,
            published_at=self.clock(),
        )

    def _publish(self, req: PublishRequest) -> tuple[str, str | None]:
        video = Path(req.video_key)
        size = video.stat().st_size
        if size > MAX_FILE_BYTES:
            raise InstagramPublishError(
                f"{video.name}: {size} byte, Instagram accetta al più 100 MB"
            )
        token = self.tokens.valid(self.clock())
        base = self.config.base_url

        created = self._check(
            self.client.post(
                f"{base}/{token.user_id}/media",
                data={
                    "media_type": "REELS",
                    "upload_type": "resumable",
                    "caption": req.caption,
                    "share_to_feed": str(self.config.share_to_feed).lower(),
                    "access_token": token.access_token,
                },
            ),
            "creazione del container",
        )
        container_id = str(created["id"])
        upload_url = created.get("uri") or RUPLOAD_URL.format(
            version=self.config.graph_version, container_id=container_id
        )
        log.info("instagram_container", clip_id=req.clip_id, container_id=container_id)

        uploaded = self._check(
            self.client.post(
                upload_url,
                headers={
                    "Authorization": f"OAuth {token.access_token}",
                    "offset": "0",
                    "file_size": str(size),
                },
                content=video.read_bytes(),
            ),
            "upload del video",
        )
        if uploaded.get("success") is False:
            raise InstagramPublishError(f"upload del video non riuscito: {uploaded}")

        self._wait_until_ready(base, container_id, token.access_token)

        published = self._check(
            self.client.post(
                f"{base}/{token.user_id}/media_publish",
                data={"creation_id": container_id, "access_token": token.access_token},
            ),
            "pubblicazione",
        )
        media_id = str(published["id"])
        permalink = self._permalink(base, media_id, token.access_token)
        log.info("instagram_published", clip_id=req.clip_id, media_id=media_id, permalink=permalink)
        return media_id, permalink

    def _wait_until_ready(self, base: str, container_id: str, access_token: str) -> None:
        waited = 0.0
        while True:
            status = self._check(
                self.client.get(
                    f"{base}/{container_id}",
                    params={"fields": "status_code,status", "access_token": access_token},
                ),
                "stato del container",
            )
            code = status.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise InstagramPublishError(
                    f"Instagram non ha accettato il video ({code}): {status.get('status', '')}"
                )
            if waited >= self.config.max_wait_s:
                raise InstagramPublishError(
                    f"video ancora in elaborazione dopo {waited:.0f} s (stato {code})"
                )
            self.sleep(self.config.poll_interval_s)
            waited += self.config.poll_interval_s

    def _permalink(self, base: str, media_id: str, access_token: str) -> str | None:
        try:
            response = self.client.get(
                f"{base}/{media_id}", params={"fields": "permalink", "access_token": access_token}
            )
            if response.status_code == httpx.codes.OK:
                link: str | None = response.json().get("permalink")
                return link
        except httpx.HTTPError:
            pass
        return None  # il post è pubblicato comunque: il link manca solo nel report

    @staticmethod
    def _check(response: httpx.Response, step: str) -> dict[str, Any]:
        if response.status_code != httpx.codes.OK:
            raise InstagramPublishError(f"{step}: {graph_error(response)}")
        data: dict[str, Any] = response.json()
        return data

    def _result(self, req: PublishRequest, status: PublishStatus, **fields: Any) -> PublishResult:
        return PublishResult(
            clip_id=req.clip_id,
            platform=req.platform,
            account_id=req.account_id,
            idempotency_key=req.idempotency_key,
            status=status,
            **fields,
        )
