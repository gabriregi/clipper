"""Token di Instagram fuori dal repository, con rinnovo automatico (ADR 0024).

Il token dell'Instagram API con login Instagram dura 60 giorni e si rinnova (per altri 60)
con `refresh_access_token` se ha almeno 24 ore. Sta in `~/.clipper/instagram.json`, mai nel
repo né in `.env` (AGENTS.md: niente segreti committati).
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import structlog

from clipper.publishing.config import InstagramConfig

INSTAGRAM_TOKEN_NAME = "instagram.json"
# Durata dichiarata da Meta per i token long-lived dell'Instagram API.
LONG_LIVED = timedelta(days=60)
# Un token più giovane di così non si può rinnovare.
MIN_AGE_FOR_REFRESH = timedelta(hours=24)

log = structlog.get_logger(__name__)


class InstagramAuthError(RuntimeError):
    """Token mancante, scaduto o rifiutato: serve `clipper auth instagram`."""


@dataclass(frozen=True, slots=True)
class InstagramToken:
    access_token: str
    user_id: str
    username: str
    obtained_at: datetime
    expires_at: datetime

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["obtained_at"] = self.obtained_at.isoformat()
        data["expires_at"] = self.expires_at.isoformat()
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> InstagramToken:
        return cls(
            access_token=data["access_token"],
            user_id=str(data["user_id"]),
            username=data["username"],
            obtained_at=datetime.fromisoformat(data["obtained_at"]),
            expires_at=datetime.fromisoformat(data["expires_at"]),
        )


def graph_error(response: httpx.Response) -> str:
    """Il messaggio d'errore di Meta, se c'è, altrimenti l'inizio del corpo."""
    try:
        err = response.json().get("error", {})
        message = err.get("error_user_msg") or err.get("message")
        if message:
            return f"HTTP {response.status_code}: {message}"
    except ValueError:
        pass
    return f"HTTP {response.status_code}: {response.text[:200]}"


class InstagramTokenStore:
    def __init__(
        self, path: Path, config: InstagramConfig, client: httpx.Client | None = None
    ) -> None:
        self.path = path
        self.config = config
        self.client = client or httpx.Client(timeout=30.0)

    def load(self) -> InstagramToken:
        if not self.path.exists():
            raise InstagramAuthError(
                "nessun token Instagram: esegui `uv run clipper auth instagram <token>`"
            )
        return InstagramToken.from_json(json.loads(self.path.read_text(encoding="utf-8")))

    def save(self, token: InstagramToken) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(token.to_json(), indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def register(self, access_token: str, now: datetime) -> InstagramToken:
        """Verifica un token appena generato (chi è l'account) e lo salva."""
        response = self.client.get(
            f"{self.config.base_url}/me",
            params={"fields": "user_id,username", "access_token": access_token},
        )
        if response.status_code != httpx.codes.OK:
            raise InstagramAuthError(f"token rifiutato da Instagram: {graph_error(response)}")
        me = response.json()
        user_id = str(me.get("user_id") or me.get("id") or "")
        if not user_id:
            raise InstagramAuthError(f"risposta di /me senza user_id: {me}")
        token = InstagramToken(
            access_token=access_token,
            user_id=user_id,
            username=str(me.get("username", "")),
            obtained_at=now,
            expires_at=now + LONG_LIVED,
        )
        self.save(token)
        return token

    def valid(self, now: datetime) -> InstagramToken:
        """Il token, rinnovato se scade entro `refresh_before_days`; errore se è scaduto."""
        token = self.load()
        if now >= token.expires_at:
            raise InstagramAuthError(
                f"token Instagram scaduto il {token.expires_at:%Y-%m-%d}: rigeneralo e "
                "rieseguire `clipper auth instagram`"
            )
        due = token.expires_at - now < timedelta(days=self.config.refresh_before_days)
        if due and now - token.obtained_at >= MIN_AGE_FOR_REFRESH:
            token = self._refresh(token, now)
        return token

    def _refresh(self, token: InstagramToken, now: datetime) -> InstagramToken:
        response = self.client.get(
            f"{self.config.graph_host.rstrip('/')}/refresh_access_token",
            params={"grant_type": "ig_refresh_token", "access_token": token.access_token},
        )
        if response.status_code != httpx.codes.OK:
            # Non è fatale finché il token vecchio vale: si riprova al prossimo run.
            log.warning("instagram_token_refresh_failed", error=graph_error(response))
            return token
        data = response.json()
        refreshed = InstagramToken(
            access_token=data["access_token"],
            user_id=token.user_id,
            username=token.username,
            obtained_at=now,
            expires_at=now
            + timedelta(seconds=int(data.get("expires_in", LONG_LIVED.total_seconds()))),
        )
        self.save(refreshed)
        log.info("instagram_token_refreshed", expires_at=refreshed.expires_at.isoformat())
        return refreshed
