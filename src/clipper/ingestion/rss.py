"""Fallback RSS: lo stesso feed Atom di WebSub, letto a polling (PLAN §3, `rss_poll_interval_s`).

Copre le notifiche perse: non distingue i video già visti, ci pensa `ingest_entries`
(insert-or-ignore su `video_id`), quindi interrogare lo stesso canale più volte è innocuo.
"""

from __future__ import annotations

import httpx

from clipper.ingestion.websub import AtomEntry, parse_atom_notification, topic_url_for_channel


def poll_channel_feed(client: httpx.Client, channel_id: str) -> list[AtomEntry]:
    response = client.get(topic_url_for_channel(channel_id))
    response.raise_for_status()
    return parse_atom_notification(response.content)
