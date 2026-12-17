"""Entry point della CLI `clipper`."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

import typer

from clipper.doctor import format_report, run_checks
from clipper.logs import configure_logging
from clipper.settings import Settings, get_settings

app = typer.Typer(help="Pipeline di clipping self-hosted.", no_args_is_help=True)
db_app = typer.Typer(help="Migrazioni del database.", no_args_is_help=True)
app.add_typer(db_app, name="db")
storage_app = typer.Typer(help="Object storage.", no_args_is_help=True)
app.add_typer(storage_app, name="storage")
queue_app = typer.Typer(help="Coda, retry e kill switch.", no_args_is_help=True)
app.add_typer(queue_app, name="queue")
ingestion_app = typer.Typer(help="WebSub e ingestion.", no_args_is_help=True)
app.add_typer(ingestion_app, name="ingestion")
acquisition_app = typer.Typer(help="Drop folder e download del raw footage.", no_args_is_help=True)
app.add_typer(acquisition_app, name="acquisition")
review_app = typer.Typer(help="Bot Telegram di review.", no_args_is_help=True)
app.add_typer(review_app, name="review")
publish_app = typer.Typer(help="Coda di pubblicazione sui social (ADR 0024).", no_args_is_help=True)
app.add_typer(publish_app, name="publish")
auth_app = typer.Typer(help="Collegamento degli account social.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")


@app.callback()
def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)


@app.command()
def doctor(
    as_json: Annotated[bool, typer.Option("--json", help="Report in JSON.")] = False,
) -> None:
    """Verifica ffmpeg+libass, Postgres, Redis, MinIO e Ollama."""
    settings = get_settings()
    results = run_checks(settings)
    if as_json:
        typer.echo(json.dumps([asdict(r) for r in results], indent=2))
    else:
        typer.echo(format_report(results, settings))
    if not all(r.ok for r in results):
        raise typer.Exit(code=1)


@app.command()
def process(
    source: Annotated[Path, typer.Argument(help="File video sorgente locale.")],
    out: Annotated[Path, typer.Option("--out", help="Cartella di output.")] = Path("output"),
    max_clips: Annotated[int, typer.Option("--max-clips", help="Limite di clip da rendere.")] = 3,
    no_llm: Annotated[
        bool, typer.Option("--no-llm", help="Solo pre-filtro, senza giudizio dell'LLM.")
    ] = False,
    no_reframe: Annotated[
        bool, typer.Option("--no-reframe", help="Crop centrale, senza cercare il volto.")
    ] = False,
    min_duration: Annotated[
        float | None,
        typer.Option(
            "--min-duration", help="Durata minima delle clip in s (sovrascrive la config)."
        ),
    ] = None,
    max_duration: Annotated[
        float | None,
        typer.Option(
            "--max-duration", help="Durata massima delle clip in s (sovrascrive la config)."
        ),
    ] = None,
) -> None:
    """Pipeline end-to-end su un file locale: audio, ASR, candidati, scoring, caption, render.

    Le clip escono in ordine di score (`clip_00` è la migliore), mai sovrapposte; il perché
    della scelta è in `scores.json` nella cartella di output. Senza reframe (crop centrale,
    WP-13).
    """
    from clipper.contracts import LLMProvider
    from clipper.llm import OllamaProvider
    from clipper.processing.pipeline import process_video

    settings = get_settings()
    llm: LLMProvider | None = None if no_llm else OllamaProvider.from_config(settings)
    kwargs = _pipeline_kwargs(settings, min_duration, max_duration, no_reframe=no_reframe)
    outputs = process_video(source, out, llm=llm, max_clips=max_clips, **kwargs)
    if not outputs:
        typer.echo("nessun candidato entro i limiti di durata: nessuna clip prodotta")
        raise typer.Exit(code=1)
    for path in outputs:
        typer.echo(str(path))


def _pipeline_kwargs(
    settings: Settings,
    min_duration: float | None,
    max_duration: float | None,
    *,
    no_reframe: bool,
) -> dict[str, Any]:
    """Configurazione di `process_video` comune a `process` e `batch`."""
    from clipper.metadata import MetadataConfig
    from clipper.processing.asr import ASRConfig
    from clipper.processing.candidates import CandidateConfig
    from clipper.processing.captions import BrandConfig
    from clipper.processing.pipeline import with_duration
    from clipper.processing.reframe import ReframeConfig
    from clipper.processing.render import RenderConfig
    from clipper.processing.scoring import ScoringConfig

    config_dir = settings.config_dir
    try:
        candidate_config, scoring_config = with_duration(
            CandidateConfig.from_config(config_dir),
            ScoringConfig.from_config(config_dir),
            min_duration,
            max_duration,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    return {
        "ffmpeg_bin": settings.ffmpeg_bin,
        "asr_config": ASRConfig.from_config(config_dir),
        "candidate_config": candidate_config,
        "scoring_config": scoring_config,
        "brand": BrandConfig.from_config(config_dir),
        "render_config": RenderConfig.from_config(config_dir),
        "reframe_config": None if no_reframe else ReframeConfig.from_config(config_dir),
        "metadata_config": MetadataConfig.from_config(config_dir),
    }


@app.command()
def batch(
    inbox: Annotated[Path, typer.Argument(help="Cartella con i video da trasformare in clip.")],
    out: Annotated[
        Path | None, typer.Option("--out", help="Cartella delle clip (default: config/batch.yaml).")
    ] = None,
    max_clips: Annotated[
        int | None, typer.Option("--max-clips", help="Clip per video (default: config).")
    ] = None,
    min_duration: Annotated[
        float | None, typer.Option("--min-duration", help="Durata minima delle clip in s.")
    ] = None,
    max_duration: Annotated[
        float | None, typer.Option("--max-duration", help="Durata massima delle clip in s.")
    ] = None,
    no_reframe: Annotated[
        bool, typer.Option("--no-reframe", help="Crop centrale, senza cercare il volto.")
    ] = False,
    list_only: Annotated[
        bool, typer.Option("--list", help="Mostra lo stato dei video senza processare nulla.")
    ] = False,
    retry_failed: Annotated[
        bool, typer.Option("--retry-failed", help="Riprova anche i video già abbandonati.")
    ] = False,
) -> None:
    """Processa i video nuovi di una cartella, uno alla volta (ADR 0020).

    Da lanciare ogni ora con l'Utilità di pianificazione
    (`scripts/windows/install-batch-task.ps1`). Ogni video finisce in una sottocartella di
    `--out` con clip, testi dei post e `scores.json`; `batch_state.json` ricorda cosa è già
    fatto, così un video non si rifà mai due volte, anche se rinominato. Se un altro batch
    è in corso esce subito.
    """
    import json
    from dataclasses import replace

    from clipper.acquisition import DropFolderConfig
    from clipper.batch import BatchConfig, ProcessResult, describe, format_summary, run_batch
    from clipper.llm import OllamaProvider
    from clipper.processing.pipeline import process_video
    from clipper.processing.scoring import REPORT_NAME

    settings = get_settings()
    config = BatchConfig.from_config(settings.config_dir)
    config = replace(
        config,
        out_dir=out if out is not None else config.out_dir,
        clips_per_video=max_clips if max_clips is not None else config.clips_per_video,
        min_duration_s=min_duration if min_duration is not None else config.min_duration_s,
        max_duration_s=max_duration if max_duration is not None else config.max_duration_s,
    )
    drop_config = DropFolderConfig.from_config(settings.config_dir)
    if not inbox.is_dir():
        raise typer.BadParameter(f"{inbox} non è una cartella")

    if list_only:
        rows = describe(inbox, config, drop_config)
        for name, label in rows:
            typer.echo(f"{name}: {label}")
        typer.echo(f"{len(rows)} video in {inbox}")
        return

    llm = OllamaProvider.from_config(settings)
    kwargs = _pipeline_kwargs(
        settings, config.min_duration_s, config.max_duration_s, no_reframe=no_reframe
    )

    def process_one(source: Path, out_dir: Path) -> ProcessResult:
        outputs = process_video(
            source, out_dir, llm=llm, max_clips=config.clips_per_video, **kwargs
        )
        report = out_dir / REPORT_NAME
        llm_used = bool(json.loads(report.read_text("utf-8"))["llm_used"]) if outputs else False
        return ProcessResult(clips=len(outputs), llm_used=llm_used)

    summary = run_batch(
        inbox, config, drop_config, process_one, llm_ready=llm.is_ready, retry_failed=retry_failed
    )
    for line in format_summary(summary):
        typer.echo(line)
    if not summary.ok:
        raise typer.Exit(code=1)


ClipsOption = Annotated[
    Path | None,
    typer.Option("--clips", help="Cartella delle clip (default: out_dir di config/batch.yaml)."),
]


def _clips_root(clips: Path | None) -> Path:
    from clipper.batch import BatchConfig

    return (
        clips if clips is not None else BatchConfig.from_config(get_settings().config_dir).out_dir
    )


def _kill_switch(root: Path) -> Any:
    from clipper.publishing.flags import FLAGS_NAME, FileFlags
    from clipper.queue.kill_switch import KillSwitch

    return KillSwitch(FileFlags(root / FLAGS_NAME), get_settings().kill_switch)


@publish_app.command("run")
def publish_run(clips: ClipsOption = None) -> None:
    """Mette in coda le clip nuove e pubblica quelle arrivate all'ora giusta.

    Da lanciare ogni 15 minuti (`scripts/windows/install-publish-task.ps1`). Al più un post
    per piattaforma a ogni giro. Con DRY_RUN=true (default) simula; con il kill switch
    attivo (default) aggiorna solo la coda.
    """
    from datetime import UTC, datetime

    from clipper.contracts import Platform, Publisher
    from clipper.publishing import (
        InstagramPublisher,
        InstagramTokenStore,
        PublishingConfig,
        run_publishing,
    )
    from clipper.publishing.tokens import INSTAGRAM_TOKEN_NAME
    from clipper.queue.guard import GuardedPublisher

    settings = get_settings()
    root = _clips_root(clips)
    config = PublishingConfig.from_config(settings.config_dir)
    kill_switch = _kill_switch(root)
    tokens = InstagramTokenStore(settings.clipper_home / INSTAGRAM_TOKEN_NAME, config.instagram)
    inner: dict[Platform, Publisher] = {
        Platform.INSTAGRAM: InstagramPublisher(config.instagram, tokens),
    }
    publishers: dict[Platform, Publisher] = {
        platform: GuardedPublisher(pub, kill_switch, force_dry_run=settings.dry_run)
        for platform, pub in inner.items()
    }
    report = run_publishing(
        root,
        config,
        publishers,
        dry_run=settings.dry_run,
        kill_switch_active=kill_switch.is_active(),
        now=datetime.now(UTC),
    )
    mode = "prova (DRY_RUN)" if settings.dry_run else "reale"
    typer.echo(f"modalità {mode}; {report.planned} post nuovi in coda")
    if report.kill_switch:
        typer.echo("kill switch attivo: nessun post (clipper publish kill-switch off per attivare)")
    for item in report.published:
        typer.echo(f"  pubblicato {item.platform.value:9} {item.clip}  {item.permalink or ''}")
    for item in report.simulated:
        typer.echo(f"  simulato   {item.platform.value:9} {item.clip}")
    for item in report.rescheduled:
        typer.echo(
            f"  spostato   {item.platform.value:9} {item.clip} → {item.scheduled_at:%d/%m %H:%M}"
        )
    for item in report.failed:
        typer.echo(f"  ERRORE     {item.platform.value:9} {item.clip}: {item.error}")
    for item in report.to_verify:
        typer.echo(f"  VERIFICA   {item.platform.value:9} {item.clip}: {item.error}")
    if not report.ok:
        raise typer.Exit(code=1)


@publish_app.command("status")
def publish_status(
    clips: ClipsOption = None,
    limit: Annotated[int, typer.Option("--limit", help="Prossimi post da mostrare.")] = 15,
) -> None:
    """I prossimi post in coda e quelli pubblicati, falliti o da verificare."""
    from datetime import UTC, datetime

    from clipper.publishing import ItemStatus, PublishingConfig, PublishQueue
    from clipper.publishing.queue import QUEUE_NAME

    settings = get_settings()
    root = _clips_root(clips)
    tz = PublishingConfig.from_config(settings.config_dir).timezone
    queue = PublishQueue.load(root / QUEUE_NAME)
    items = sorted(queue.items.values(), key=lambda i: i.scheduled_at)
    counts = {s: sum(i.status is s for i in items) for s in ItemStatus}
    typer.echo(
        "  ".join(f"{s.value}={n}" for s, n in counts.items())
        + f"  kill_switch={'attivo' if _kill_switch(root).is_active() else 'disattivo'}"
        + f"  DRY_RUN={'sì' if settings.dry_run else 'no'}"
    )
    now = datetime.now(UTC)
    upcoming = [i for i in items if i.status is ItemStatus.QUEUED][:limit]
    if upcoming:
        typer.echo("prossimi:")
    for item in upcoming:
        late = "  (in ritardo)" if item.scheduled_at < now else ""
        when = item.scheduled_at.astimezone(tz)
        typer.echo(
            f"  {item.short_id}  {when:%a %d/%m %H:%M}  {item.platform.value:9} {item.clip}{late}"
        )
    others = [i for i in items if i.status is not ItemStatus.QUEUED]
    for item in others[-limit:]:
        detail = item.permalink or item.error or ""
        typer.echo(
            f"  {item.short_id}  {item.status.value:10} {item.platform.value:9} "
            f"{item.clip}  {detail}"
        )


@publish_app.command("kill-switch")
def publish_kill_switch(
    action: Annotated[str, typer.Argument(help="on, off oppure status.")],
    clips: ClipsOption = None,
) -> None:
    """Blocca (on) o sblocca (off) ogni pubblicazione. Default: attivo, da KILL_SWITCH in .env."""
    kill_switch = _kill_switch(_clips_root(clips))
    if action == "on":
        kill_switch.activate()
    elif action == "off":
        kill_switch.deactivate()
    elif action != "status":
        raise typer.BadParameter("usa 'on', 'off' o 'status'")
    typer.echo("attivo" if kill_switch.is_active() else "disattivo")


@publish_app.command("requeue")
def publish_requeue(
    item_id: Annotated[str, typer.Argument(help="ID mostrato da `clipper publish status`.")],
    clips: ClipsOption = None,
) -> None:
    """Rimette in coda un post fallito o da verificare (dopo aver controllato sul social)."""
    from datetime import UTC, datetime

    from clipper.publishing import ItemStatus, PublishingConfig, PublishQueue
    from clipper.publishing.queue import QUEUE_NAME, next_free_slot

    settings = get_settings()
    queue = PublishQueue.load(_clips_root(clips) / QUEUE_NAME)
    item = queue.find(item_id)
    if item is None:
        raise typer.BadParameter(f"nessun post (o più di uno) con ID {item_id!r}")
    if item.status is ItemStatus.PUBLISHED:
        raise typer.BadParameter("già pubblicato: non lo rimetto in coda")
    config = PublishingConfig.from_config(settings.config_dir)
    slot = next_free_slot(queue, item.platform, config, datetime.now(UTC))
    queue.update(item.key, status=ItemStatus.QUEUED, attempts=0, error=None, scheduled_at=slot)
    typer.echo(
        f"{item.clip} ({item.platform.value}) di nuovo in coda per "
        f"{slot.astimezone(config.timezone):%d/%m %H:%M}"
    )


@auth_app.command("instagram")
def auth_instagram(
    token: Annotated[str, typer.Argument(help="Token generato nella dashboard dell'app Meta.")],
) -> None:
    """Salva il token dell'Instagram API (login Instagram) in ~/.clipper, fuori dal repo."""
    from datetime import UTC, datetime

    from clipper.publishing import InstagramTokenStore, PublishingConfig
    from clipper.publishing.tokens import INSTAGRAM_TOKEN_NAME, InstagramAuthError

    settings = get_settings()
    config = PublishingConfig.from_config(settings.config_dir)
    store = InstagramTokenStore(settings.clipper_home / INSTAGRAM_TOKEN_NAME, config.instagram)
    try:
        saved = store.register(token.strip(), datetime.now(UTC))
    except InstagramAuthError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(
        f"collegato @{saved.username} (id {saved.user_id}); token valido fino al "
        f"{saved.expires_at:%d/%m/%Y}, si rinnova da solo. Salvato in {store.path}"
    )


@db_app.command("upgrade")
def db_upgrade(revision: Annotated[str, typer.Argument()] = "head") -> None:
    """Applica le migrazioni fino a `revision` (default: head)."""
    from clipper.db import migrate

    migrate.upgrade(get_settings().database_url, revision)


@db_app.command("downgrade")
def db_downgrade(revision: Annotated[str, typer.Argument()]) -> None:
    """Annulla le migrazioni fino a `revision` (es. `-1` o `base`)."""
    from clipper.db import migrate

    migrate.downgrade(get_settings().database_url, revision)


@storage_app.command("retention")
def storage_retention(
    apply: Annotated[bool, typer.Option("--apply", help="Cancella davvero.")] = False,
) -> None:
    """Elenca (o con --apply cancella) raw e render scaduti secondo config/storage.yaml."""
    from datetime import UTC, datetime

    from clipper.db.engine import make_engine, make_session_factory
    from clipper.storage.retention import RetentionPolicy, collect_facts, run_retention
    from clipper.storage.s3 import S3Storage

    settings = get_settings()
    policy = RetentionPolicy.from_config(settings.config_dir)
    with make_session_factory(make_engine(settings.database_url))() as session:
        facts = collect_facts(session, policy)
    storage = S3Storage.from_settings(settings)
    expired = run_retention(storage, facts, policy, datetime.now(UTC), dry_run=not apply)
    for key in expired:
        typer.echo(key)
    verb = "cancellati" if apply else "da cancellare (dry run, usa --apply)"
    typer.echo(f"{len(expired)} oggetti {verb}")


@queue_app.command("status")
def queue_status(stage: Annotated[str, typer.Argument(help="Es. processing, publish.")]) -> None:
    """Conteggi pendenti/retry/DLQ per uno stadio, e stato del kill switch."""
    from clipper.queue import BackoffPolicy, JobQueue, KillSwitch, make_redis_client

    settings = get_settings()
    redis = make_redis_client(settings)
    queue = JobQueue(redis, BackoffPolicy.from_config(settings.config_dir))  # type: ignore[arg-type]
    kill_switch = KillSwitch(redis, settings.kill_switch)
    typer.echo(f"stage={stage}")
    typer.echo(f"  pending={queue.pending_count(stage)}")
    typer.echo(f"  retry={queue.retry_count(stage)}")
    typer.echo(f"  dlq={queue.dlq_count(stage)}")
    typer.echo(f"kill_switch={'attivo' if kill_switch.is_active() else 'disattivo'}")


@queue_app.command("kill-switch")
def queue_kill_switch(
    action: Annotated[str, typer.Argument(help="on, off oppure status.")],
) -> None:
    """Attiva/disattiva il kill switch globale: blocca ogni Publisher.publish (PLAN §8)."""
    from clipper.queue import KillSwitch, make_redis_client

    settings = get_settings()
    kill_switch = KillSwitch(make_redis_client(settings), settings.kill_switch)
    if action == "on":
        kill_switch.activate()
    elif action == "off":
        kill_switch.deactivate()
    elif action != "status":
        raise typer.BadParameter("usa 'on', 'off' o 'status'")
    typer.echo("attivo" if kill_switch.is_active() else "disattivo")


@ingestion_app.command("subscribe")
def ingestion_subscribe(
    channel_id: Annotated[str, typer.Argument(help="ID canale YouTube.")],
) -> None:
    """Sottoscrive (o rinnova) un canale su WebSub e registra la lease nel DB."""
    from datetime import UTC, datetime

    import httpx

    from clipper.db.engine import make_engine, make_session_factory
    from clipper.db.repository import record_websub_subscription
    from clipper.ingestion.websub import WebSubConfig, subscription_form

    settings = get_settings()
    config = WebSubConfig.from_config(settings.config_dir)
    callback_url = f"{settings.public_base_url.rstrip('/')}/webhooks/youtube"
    form = subscription_form(channel_id, callback_url, config)
    response = httpx.post(config.hub_url, data=form, timeout=10.0)
    response.raise_for_status()
    now = datetime.now(UTC)
    with make_session_factory(make_engine(settings.database_url))() as session, session.begin():
        record_websub_subscription(session, channel_id, now, config.lease_seconds)
    typer.echo(
        f"sottoscritto {channel_id} (callback={callback_url}, lease={config.lease_seconds}s)"
    )


@ingestion_app.command("renew")
def ingestion_renew() -> None:
    """Rinnova le sorgenti la cui lease WebSub scade entro il margine configurato."""
    from datetime import UTC, datetime

    import httpx

    from clipper.db.engine import make_engine, make_session_factory
    from clipper.db.repository import record_websub_subscription, sources_due_for_websub_renewal
    from clipper.ingestion.websub import WebSubConfig, subscription_form

    settings = get_settings()
    config = WebSubConfig.from_config(settings.config_dir)
    callback_url = f"{settings.public_base_url.rstrip('/')}/webhooks/youtube"
    now = datetime.now(UTC)
    with make_session_factory(make_engine(settings.database_url))() as session, session.begin():
        due = sources_due_for_websub_renewal(session, now, config.renew_margin_s)
        for source in due:
            form = subscription_form(source.source_id, callback_url, config)
            httpx.post(config.hub_url, data=form, timeout=10.0).raise_for_status()
            record_websub_subscription(session, source.source_id, now, config.lease_seconds)
            typer.echo(f"rinnovato {source.source_id}")
    if not due:
        typer.echo("nessuna sorgente da rinnovare")


@ingestion_app.command("poll-rss")
def ingestion_poll_rss(
    channel_id: Annotated[str, typer.Argument(help="ID canale YouTube.")],
) -> None:
    """Fallback: legge il feed RSS pubblico del canale (PLAN §3), utile se WebSub non arriva."""
    import httpx

    from clipper.db.engine import make_engine, make_session_factory
    from clipper.ingestion.pipeline import ingest_entries
    from clipper.ingestion.rss import poll_channel_feed
    from clipper.queue import BackoffPolicy, JobQueue, make_redis_client

    settings = get_settings()
    with httpx.Client() as client:
        entries = poll_channel_feed(client, channel_id)
    redis = make_redis_client(settings)
    queue = JobQueue(redis, BackoffPolicy.from_config(settings.config_dir))  # type: ignore[arg-type]
    with make_session_factory(make_engine(settings.database_url))() as session, session.begin():
        new_count = ingest_entries(session, queue, entries)
    typer.echo(f"{len(entries)} video nel feed, {new_count} nuovi")


@acquisition_app.command("scan")
def acquisition_scan(
    source_id: Annotated[
        str | None,
        typer.Argument(help="Solo questa sorgente; se omesso, tutte quelle con drop folder."),
    ] = None,
) -> None:
    """Acquisisce i file stabili nelle drop folder configurate (`sources.footage_source`)."""
    from clipper.acquisition import DropFolderConfig, drop_folder_path, scan_and_acquire_drop_folder
    from clipper.db.engine import make_engine, make_session_factory
    from clipper.db.models import Source
    from clipper.storage.s3 import S3Storage

    settings = get_settings()
    config = DropFolderConfig.from_config(settings.config_dir)
    storage = S3Storage.from_settings(settings)
    with make_session_factory(make_engine(settings.database_url))() as session, session.begin():
        query = session.query(Source)
        if source_id is not None:
            query = query.filter(Source.source_id == source_id)
        total = 0
        for source in query:
            directory = drop_folder_path(source.footage_source)
            if directory is None:
                continue
            keys = scan_and_acquire_drop_folder(
                session, storage, source.source_id, directory, config
            )
            for key in keys:
                typer.echo(key)
            total += len(keys)
    typer.echo(f"{total} file acquisiti")


@acquisition_app.command("download-url")
def acquisition_download_url(
    source_id: Annotated[str, typer.Argument()],
    video_id: Annotated[str, typer.Argument()],
    url: Annotated[str, typer.Argument(help="URL diretto fornito dalla campagna.")],
) -> None:
    """Scarica il raw footage da un URL della campagna (non yt-dlp) e lo porta ad ACQUIRED."""
    import httpx

    from clipper.acquisition import acquire_file, download_raw_footage
    from clipper.db.engine import make_engine, make_session_factory
    from clipper.storage.s3 import S3Storage

    settings = get_settings()
    storage = S3Storage.from_settings(settings)
    dest = Path(video_id.replace(":", "_")) / Path(url).name
    with httpx.Client(timeout=None, follow_redirects=True) as client:
        local_path = download_raw_footage(client, url, dest)
    with make_session_factory(make_engine(settings.database_url))() as session, session.begin():
        key = acquire_file(session, storage, source_id, video_id, local_path)
    typer.echo(key)


@review_app.command("run")
def review_run() -> None:
    """Avvia il bot Telegram in polling (PLAN §8). Ferma con Ctrl+C."""
    from clipper.review_bot.app import run

    run()


@review_app.command("check-timeouts")
def review_check_timeouts() -> None:
    """Applica l'azione di default alle clip il cui timeout di review è scaduto (PLAN §5).

    Da schedulare periodicamente; il bot in `review run` lo fa anche da solo (job_queue).
    """
    import asyncio

    from clipper.db.engine import make_engine, make_session_factory
    from clipper.review_bot.client import PTBAdapter
    from clipper.review_bot.handlers import ReviewConfig, apply_timeout_defaults

    settings = get_settings()
    config = ReviewConfig.from_config(settings.config_dir)

    async def _run() -> list[str]:
        import telegram

        bot = telegram.Bot(token=settings.telegram_bot_token)
        client = PTBAdapter(bot)
        session_factory = make_session_factory(make_engine(settings.database_url))
        async with bot:
            with session_factory() as session, session.begin():
                return await apply_timeout_defaults(
                    client, session, settings.telegram_review_chat_id, config
                )

    applied = asyncio.run(_run())
    typer.echo(
        f"{len(applied)} clip con timeout applicato" if applied else "nessun timeout scaduto"
    )
