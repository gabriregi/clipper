"""FastAPI app: endpoint WebSub e, in futuro, eventi interni e callback di review (PLAN §8).

`create_app` accetta `session_factory`/`queue` per i test (SQLite in memoria, `FakeRedis`);
l'istanza `app` di produzione usa Postgres e Redis veri, creati alla partenza.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from clipper.api.websub import router as websub_router
from clipper.queue import JobQueue


def create_app(
    session_factory: sessionmaker[Session] | None = None,
    queue: JobQueue | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.session_factory = session_factory or _default_session_factory()
        app.state.queue = queue or _default_queue()
        yield

    app = FastAPI(title="clipper", lifespan=lifespan)
    app.include_router(websub_router)
    return app


def _default_session_factory() -> sessionmaker[Session]:
    from clipper.db.engine import make_engine, make_session_factory
    from clipper.settings import get_settings

    return make_session_factory(make_engine(get_settings().database_url))


def _default_queue() -> JobQueue:
    from clipper.queue import BackoffPolicy, make_redis_client
    from clipper.settings import get_settings

    settings = get_settings()
    redis = make_redis_client(settings)
    return JobQueue(redis, BackoffPolicy.from_config(settings.config_dir))  # type: ignore[arg-type]


app = create_app()
