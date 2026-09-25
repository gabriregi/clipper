# ADR 0001 — Scelte di bootstrap (WP-00)

Stato: accettato · 2026-09-26

## Contesto
WP-00 deve rendere il repo eseguibile (uv, compose, CI, `clipper doctor`) senza anticipare il lavoro dei WP successivi.

## Decisioni
- **CLI con Typer.** Dipendenza leggera, sottocomandi tipizzati, `CliRunner` per i test.
- **`doctor` usa i client nativi**, non SQLAlchemy/boto3: `psycopg` (`SHOW server_version`), `redis` (`PING`), `httpx` su `/minio/health/live` e `/api/version` di Ollama. `psycopg` e `redis` servono comunque a WP-02/WP-04; SQLAlchemy e boto3 li introducono WP-02 e WP-03.
- **libass verificato dai filtri**: `ffmpeg -filters` deve esporre `ass` e `subtitles`.
- **Ogni check non solleva mai**: un servizio giù è un `KO` con motivo; exit code 1 se almeno un check fallisce.
- **Extra pesanti aggiunti dal WP che li usa** (`asr` in WP-08, `vision` in WP-13, `nlp` in WP-14, `ranker` in WP-21): `uv sync --all-extras` resta veloce finché non servono.
- **Servizi applicativi `api`, `worker`, `bot` fuori da compose per ora**: entrano con WP-06, WP-04, WP-12, quando esiste il codice da avviare. Il bucket MinIO lo crea il servizio one-shot `minio-init`.
- **Immagine MinIO fissata a una release** (`RELEASE.2025-04-22T22-12-26Z`): `latest` non è più aggiornato con regolarità e cambia contenuto senza preavviso.

## Conseguenze
In CI un job `integration` avvia compose, esegue `clipper doctor` e `pytest -m integration`.
