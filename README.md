# clipper

Pipeline di clipping gratuita e self-hosted. Piano: [docs/PLAN.md](docs/PLAN.md). Regole per agenti: [AGENTS.md](AGENTS.md). Setup sulla macchina Windows: [docs/SETUP-windows.md](docs/SETUP-windows.md).

```bash
cp .env.example .env
uv sync --all-extras
docker compose up -d
uv run clipper doctor
uv run clipper db upgrade
```

`docker compose up -d` avvia anche `api`, che espone `/webhooks/youtube` (WebSub, PLAN §3) su `:8000`. Per riceverlo da YouTube serve un URL pubblico (Cloudflare Tunnel in produzione, `PUBLIC_BASE_URL` in `.env`), poi:

```bash
uv run clipper ingestion subscribe <channel_id>
```

`clipper ingestion renew` va schedulato periodicamente (ogni poche ore) per rinnovare le lease in scadenza; `clipper ingestion poll-rss <channel_id>` copre le notifiche perse (PLAN §3).

Il bot Telegram di review (PLAN §5) non parte con `docker compose up -d`: serve un `TELEGRAM_BOT_TOKEN` valido in `.env`, quindi va avviato a parte con `docker compose --profile bot up -d bot`, oppure in locale con `uv run clipper review run`.
