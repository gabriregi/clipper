"""Entry point della CLI `clipper`."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Annotated

import typer

from clipper.doctor import format_report, run_checks
from clipper.logs import configure_logging
from clipper.settings import get_settings

app = typer.Typer(help="Pipeline di clipping self-hosted.", no_args_is_help=True)
db_app = typer.Typer(help="Migrazioni del database.", no_args_is_help=True)
app.add_typer(db_app, name="db")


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
