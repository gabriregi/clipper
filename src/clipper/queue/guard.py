"""Wrapper di sicurezza attorno a un `Publisher` qualsiasi (PLAN §8)."""

from __future__ import annotations

from dataclasses import dataclass, field

import structlog

from clipper.contracts import Platform, Publisher, PublishRequest, PublishResult, PublishStatus
from clipper.queue.kill_switch import KillSwitch

log = structlog.get_logger(__name__)


@dataclass
class GuardedPublisher:
    """Blocca ogni publish se il kill switch è attivo; impone `dry_run` se lo richiede la config.

    `DRY_RUN=true` è il default di sistema e "non va cambiato nel codice" (AGENTS.md): qui si
    applica anche se un chiamante costruisse per errore una `PublishRequest` con `dry_run=False`
    mentre `Settings.dry_run` è ancora vero. I `Publisher` veri (WP-17) si accodano dietro
    questo wrapper, non lo sostituiscono.
    """

    inner: Publisher
    kill_switch: KillSwitch
    force_dry_run: bool
    platform: Platform = field(init=False)

    def __post_init__(self) -> None:
        self.platform = self.inner.platform

    def publish(self, req: PublishRequest) -> PublishResult:
        if self.kill_switch.is_active():
            log.warning(
                "publish_blocked_by_kill_switch",
                clip_id=req.clip_id,
                platform=req.platform,
                idempotency_key=req.idempotency_key,
            )
            return PublishResult(
                clip_id=req.clip_id,
                platform=req.platform,
                account_id=req.account_id,
                idempotency_key=req.idempotency_key,
                status=PublishStatus.BLOCKED,
                error="kill switch attivo",
            )
        must_force = self.force_dry_run and not req.dry_run
        effective = req.model_copy(update={"dry_run": True}) if must_force else req
        return self.inner.publish(effective)
