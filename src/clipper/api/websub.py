"""Endpoint WebSub per YouTube (PLAN §3): GET di verifica, POST di notifica."""

from __future__ import annotations

import structlog
from fastapi import APIRouter, HTTPException, Request, Response

from clipper.ingestion.pipeline import ingest_entries
from clipper.ingestion.websub import (
    WebSubVerificationError,
    parse_atom_notification,
    verify_challenge,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/webhooks", tags=["websub"])


@router.get("/youtube")
def verify(request: Request) -> Response:
    """L'hub verifica la subscription con una GET; va rispedito `hub.challenge` in chiaro."""
    try:
        challenge = verify_challenge(request.query_params)
    except WebSubVerificationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=challenge, media_type="text/plain")


@router.post("/youtube", status_code=204)
async def notify(request: Request) -> Response:
    body = await request.body()
    entries = parse_atom_notification(body)
    session_factory = request.app.state.session_factory
    queue = request.app.state.queue
    with session_factory() as session, session.begin():
        new_count = ingest_entries(session, queue, entries)
    log.info("websub_notification", entries=len(entries), new=new_count)
    return Response(status_code=204)
