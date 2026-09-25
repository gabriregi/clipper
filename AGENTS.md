# AGENTS.md — regole per agenti di coding

Questo repository costruisce una pipeline di clipping gratuita e self-hosted. Il piano completo è in `docs/PLAN.md`; il backlog è nella sezione 13. Leggi entrambi prima di scrivere codice.

## Come scegliere cosa fare

1. Lavora su **un solo work package (WP)** alla volta, indicato nel prompt. Se non è indicato, prendi il primo WP della sezione 13.4 le cui dipendenze sono tutte su `main` e che nessun altro ha in carico.
2. Branch: `wp-XX-nome-breve`. Un WP = una pull request.
3. Prima di iniziare, rileggi i contratti in `src/clipper/contracts/`. Non duplicare modelli: importali.

## Comandi

```bash
uv sync --all-extras          # dipendenze
docker compose up -d          # postgres, redis, minio, ollama
uv run clipper doctor         # verifica ambiente
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run pytest -m "not integration"   # veloce, senza servizi
uv run pytest -m integration         # richiede docker compose
```

## Definition of done di un WP

- Tutti i criteri di accettazione del WP in `docs/PLAN.md` §13.4 sono coperti da test che passano.
- `ruff`, `mypy --strict` su `src/` e `pytest` puliti.
- Nessun test richiede rete esterna: usa `FakeProvider`, `respx`, MinIO locale e le fixture generate.
- Se hai cambiato un comportamento descritto nel piano, aggiorna `docs/PLAN.md` nello stesso change.
- Se hai preso una decisione non ovvia (libreria, algoritmo, soglia), scrivi un ADR di 10–20 righe in `docs/decisions/`.

## Regole sui contratti

- I modelli in `src/clipper/contracts/` sono l'interfaccia tra gli stadi. Cambiarli richiede un ADR e l'aggiornamento di tutti gli usi nello stesso change.
- Ogni transizione di stato passa da `ALLOWED_TRANSITIONS`; mai scrivere lo stato direttamente nel DB.
- Ogni job e ogni publish usa `idempotency_key(...)`.

## Vietato

- Automazione del browser o scraping dell'interfaccia web di qualsiasi servizio (OpusClip, YouTube Studio, TikTok, Instagram, ecc.), antidetect browser, bot che simulano un umano. Solo API ufficiali o la modalità `assisted` (pacchetto via Telegram).
- Abilitare l'adapter `yt-dlp` per una sorgente senza `rights_confirmed=true`, o usarlo nei test.
- Introdurre servizi o API a pagamento. Se una funzione sembra richiederne uno, implementa l'alternativa gratuita dietro l'interfaccia esistente e segnala il limite in un ADR.
- Pubblicare davvero da test, script o ambienti di sviluppo: `DRY_RUN=true` e kill switch attivo sono i default e non vanno cambiati nel codice.
- Committare segreti, token, file `.env`, video o modelli. Solo `.env.example` con valori finti.
- Scaricare contenuti da internet nei test. Le fixture si generano con `tests/fixtures/make_fixtures.py`.

## Stile

- Python 3.12, type hint ovunque, funzioni pure dove possibile; I/O ai bordi (storage, DB, rete).
- Log con `structlog`, sempre con `idempotency_key`, `stage`, `clip_id` quando disponibili.
- Configurazione da `config/*.yaml` e `.env` tramite `settings.py`; niente numeri magici nel codice (soglie, pesi, limiti vanno in config).
- Dipendenze pesanti solo negli extra opzionali di `pyproject.toml` e importate in modo lazy nel modulo che le usa.

## Quando sei bloccato

Se un criterio di accettazione è impossibile o ambiguo, non aggirarlo: implementa il resto, marca il test con `pytest.mark.xfail(reason=...)` spiegando il motivo e descrivi il problema nella PR.
