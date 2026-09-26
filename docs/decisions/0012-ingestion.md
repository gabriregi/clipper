# ADR 0012 — Ingestion: WebSub, RSS fallback, arricchimento, filtri (WP-06)

Stato: accettato · 2026-09-26

## Decisioni
- **Niente `google-api-python-client`.** `videos.list` è un'unica chiamata REST con chiave API: un client leggero su `httpx` (già una dipendenza) evita il client generato pesante di Google, coerente con "dipendenze pesanti solo negli extra" (AGENTS.md), anche se qui non serve nemmeno un extra.
- **Un solo parser Atom per WebSub e RSS.** La notifica push di WebSub e il feed pubblico del canale sono lo stesso formato Atom (con o senza `hub.callback` a monte): `parse_atom_notification` serve a entrambi, il fallback RSS (`ingestion/rss.py`) è quasi gratis.
- **`defusedxml` invece di `xml.etree.ElementTree`.** L'endpoint `/webhooks/youtube` è pubblico su internet: un parser XML dello stdlib è vulnerabile a bombe di entità. Verificato con un payload "billion laughs" che il parser scelto lo rifiuta.
- **Webhook veloce, arricchimento in coda.** Il POST fa solo l'upsert idempotente (mai due volte lo stesso `video_id`, PLAN §3) e accoda un job `ingestion_enrich` per ogni video nuovo (WP-04); la chiamata a YouTube Data API — la parte lenta e soggetta a quota — gira fuori dalla richiesta HTTP, in un worker che consuma quello stage.
- **Bookkeeping della subscription su `sources`**, non una tabella nuova: due colonne aggiuntive (`websub_subscribed_at`, `websub_lease_seconds`), migrazione 0002. `sources` è già "i canali che seguiamo"; una tabella dedicata avrebbe duplicato la stessa chiave primaria per un solo record per canale.
- **Filtri come funzione pura** (`IngestionFilters.rejection_reason`): live scartati sempre, Short (< `min_duration_s`, default 180s = 3 min) scartati per durata. Un video senza durata nota (arricchimento fallito) non viene scartato di default: non è un motivo per rigettarlo, è un errore da ritentare (la coda lo farà).
- **`create_app(session_factory=..., queue=...)`** invece di un singleton globale: i test iniettano SQLite/`FakeRedis`, la produzione (`app = create_app()`) usa Postgres/Redis veri, creati nel lifespan dell'app.
- **Bug trovato scrivendo i test:** `sources_due_for_websub_renewal` confrontava un `datetime` aware con uno letto da SQLite (naive, tz persa): stesso problema già risolto in WP-02 per `source_videos`, qui riapplicato con `ensure_aware`. Su Postgres (che preserva il fuso) non si sarebbe mai visto.
- **Servizio `api` in `docker-compose.yml`** (Dockerfile con `uv`, senza gli extra pesanti che non servono all'ingestion). Non costruito né avviato in questa sessione: Docker non è disponibile qui, da verificare al primo `docker compose up`.
