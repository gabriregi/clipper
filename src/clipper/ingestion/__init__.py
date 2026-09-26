"""Ingestion: WebSub, fallback RSS, arricchimento YouTube Data API e filtri (PLAN §3)."""

from clipper.ingestion.filters import IngestionFilters
from clipper.ingestion.pipeline import ENRICHMENT_STAGE, ingest_entries, run_enrichment_job
from clipper.ingestion.rss import poll_channel_feed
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
from clipper.ingestion.youtube import VideoDetails, YouTubeDataClient, parse_iso8601_duration

__all__ = [
    "ENRICHMENT_STAGE",
    "AtomEntry",
    "IngestionFilters",
    "VideoDetails",
    "WebSubConfig",
    "WebSubVerificationError",
    "YouTubeDataClient",
    "ingest_entries",
    "needs_renewal",
    "parse_atom_notification",
    "parse_iso8601_duration",
    "poll_channel_feed",
    "run_enrichment_job",
    "subscription_form",
    "topic_url_for_channel",
    "verify_challenge",
]
