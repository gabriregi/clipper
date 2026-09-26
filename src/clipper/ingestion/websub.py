"""WebSub/PubSubHubbub per YouTube (PLAN §3): verifica, notifiche Atom, rinnovo della lease.

Il feed Atom qui parsato è lo stesso sia per le notifiche push di WebSub sia per il polling
RSS di fallback (stesso formato, stesso URL con o senza `hub.callback`): un solo parser serve
a entrambi.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from defusedxml import ElementTree as SafeET

from clipper.settings import load_yaml_config

_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}


class WebSubVerificationError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class AtomEntry:
    video_id: str
    channel_id: str
    title: str
    published: datetime | None
    updated: datetime | None


@dataclass(frozen=True, slots=True)
class WebSubConfig:
    hub_url: str
    lease_seconds: int
    renew_margin_s: float

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> WebSubConfig:
        data = load_yaml_config("ingestion", config_dir)["websub"]
        return cls(
            hub_url=str(data["hub_url"]),
            lease_seconds=int(data["lease_seconds"]),
            renew_margin_s=float(data["renew_margin_s"]),
        )


def topic_url_for_channel(channel_id: str) -> str:
    return f"https://www.youtube.com/xml/feeds/videos.xml?channel_id={channel_id}"


def verify_challenge(params: Mapping[str, str]) -> str:
    """Risponde alla GET di verifica dell'hub: eco di `hub.challenge` se il mode è valido."""
    mode = params.get("hub.mode")
    challenge = params.get("hub.challenge")
    if mode not in {"subscribe", "unsubscribe"} or not challenge:
        raise WebSubVerificationError(
            f"parametri di verifica mancanti o non validi: {dict(params)}"
        )
    return challenge


def subscription_form(
    channel_id: str, callback_url: str, config: WebSubConfig, mode: str = "subscribe"
) -> dict[str, str]:
    """Il corpo form-encoded della POST di (un)subscribe verso l'hub."""
    return {
        "hub.callback": callback_url,
        "hub.topic": topic_url_for_channel(channel_id),
        "hub.mode": mode,
        "hub.lease_seconds": str(config.lease_seconds),
        "hub.verify": "async",
    }


def needs_renewal(
    subscribed_at: datetime | None, lease_seconds: int | None, now: datetime, renew_margin_s: float
) -> bool:
    """Vero se non è mai stata fatta una subscription, o se scade entro `renew_margin_s`."""
    if subscribed_at is None or lease_seconds is None:
        return True
    expires_at = subscribed_at + timedelta(seconds=lease_seconds)
    return now >= expires_at - timedelta(seconds=renew_margin_s)


def _parse_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def parse_atom_notification(xml_bytes: bytes) -> list[AtomEntry]:
    """Le `<entry>` di una notifica WebSub o di un feed RSS; ignora gli elementi cancellati."""
    # defusedxml: l'endpoint riceve XML da chiunque riesca a raggiungere il webhook pubblico.
    root = SafeET.fromstring(xml_bytes)
    entries = []
    for entry in root.findall("atom:entry", _NS):
        video_id = entry.findtext("yt:videoId", namespaces=_NS)
        channel_id = entry.findtext("yt:channelId", namespaces=_NS)
        if not video_id or not channel_id:
            continue
        entries.append(
            AtomEntry(
                video_id=video_id,
                channel_id=channel_id,
                title=entry.findtext("atom:title", default="", namespaces=_NS) or "",
                published=_parse_dt(entry.findtext("atom:published", namespaces=_NS)),
                updated=_parse_dt(entry.findtext("atom:updated", namespaces=_NS)),
            )
        )
    return entries
