# clipper

Pipeline di clipping gratuita e self-hosted. Piano: [docs/PLAN.md](docs/PLAN.md). Regole per agenti: [AGENTS.md](AGENTS.md). Setup sulla macchina Windows: [docs/SETUP-windows.md](docs/SETUP-windows.md).

```bash
cp .env.example .env
uv sync --all-extras
docker compose up -d
uv run clipper doctor
uv run clipper db upgrade
```

Per provare il motore su un video locale bastano ffmpeg, i modelli Whisper e Ollama (niente Docker):

```bash
uv run clipper process video.mp4 --out output --max-clips 3
```

Le clip escono in ordine di score (`output/clip_00.mp4` è la migliore), non si sovrappongono e con Ollama attivo hanno i tagli rifiniti dall'LLM e superano una soglia di qualità; `output/scores.json` spiega la scelta. Senza Ollama, o con `--no-llm`, si usa solo il pre-filtro (ADR 0015, 0016). Durate e pesi: `config/candidates.yaml` e `config/scoring.yaml`; per un singolo video `--min-duration 25 --max-duration 35`. Il crop 9:16 si centra sul volto (modello YuNet scaricato al primo uso, `config/reframe.yaml`; `--no-reframe` per il crop centrale) e ogni clip ha un titolo proposto dall'LLM per i primi 5 s (`config/brand.yaml`, sezione `title`). Caption e titolo usano TikTok Sans, incluso nel repo (`assets/fonts`, niente da installare). ADR 0017, 0018.

`docker compose up -d` avvia anche `api`, che espone `/webhooks/youtube` (WebSub, PLAN §3) su `:8000`. Per riceverlo da YouTube serve un URL pubblico (Cloudflare Tunnel in produzione, `PUBLIC_BASE_URL` in `.env`), poi:

```bash
uv run clipper ingestion subscribe <channel_id>
```

`clipper ingestion renew` va schedulato periodicamente (ogni poche ore) per rinnovare le lease in scadenza; `clipper ingestion poll-rss <channel_id>` copre le notifiche perse (PLAN §3).

Il bot Telegram di review (PLAN §5) non parte con `docker compose up -d`: serve un `TELEGRAM_BOT_TOKEN` valido in `.env`, quindi va avviato a parte con `docker compose --profile bot up -d bot`, oppure in locale con `uv run clipper review run`.
