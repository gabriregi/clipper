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

Le clip escono in ordine di score (`output/clip_00.mp4` è la migliore), non si sovrappongono e con Ollama attivo hanno i tagli rifiniti dall'LLM e superano una soglia di qualità; `output/scores.json` spiega la scelta. Senza Ollama, o con `--no-llm`, si usa solo il pre-filtro (ADR 0015, 0016). Durate e pesi: `config/candidates.yaml` e `config/scoring.yaml`; per un singolo video `--min-duration 25 --max-duration 35`. Il crop 9:16 si centra sul volto (modello YuNet scaricato al primo uso, `config/reframe.yaml`; `--no-reframe` per il crop centrale) e ogni clip ha un titolo proposto dall'LLM per i primi 5 s (`config/brand.yaml`, sezione `title`). Caption e titolo usano TikTok Sans, incluso nel repo (`assets/fonts`, niente da installare). ADR 0017, 0018. Con Ollama attivo ogni clip ha anche i testi del post per YouTube, TikTok e Instagram (titolo, caption, hashtag) in `output/clip_00.post.txt` e `.post.json`; descrizione del creator, call to action, esempi dei vostri post migliori e regole in `config/metadata.yaml` (ADR 0019). Ogni post ha anche 2 ganci alternativi per l'A/B test e viene verificato sulla trascrizione: fatti o numeri che nella clip non si dicono fanno riscrivere i testi (ADR 0021).

Per una cartella intera di video propri, un video alla volta e solo quelli nuovi (ADR 0020):

```bash
uv run clipper batch "D:\Video\da-clippare"          # clip in clips/<video>__<hash>/
uv run clipper batch "D:\Video\da-clippare" --list   # cosa è fatto, cosa manca
```

Clip per video, durate e tentativi in `config/batch.yaml`; `clips/batch_state.json` ricorda cosa è già fatto (anche se il file viene rinominato). Per lanciarlo ogni ora: `scripts\windows\install-batch-task.ps1 -Inbox "D:\Video\da-clippare"` (dettagli in `docs/SETUP-windows.md`).

Pubblicazione automatica (ADR 0024, guida in `docs/SETUP-windows.md` §6): `uv run clipper auth instagram <token>` collega l'account, `uv run clipper publish run` mette in coda le clip nuove e pubblica quelle arrivate all'ora giusta (slot distanziati, `config/publishing.yaml`), `uv run clipper publish status` mostra la coda. Di default simula (`DRY_RUN=true`) e il kill switch è attivo: per pubblicare davvero `DRY_RUN=false` in `.env` e `uv run clipper publish kill-switch off`.

`docker compose up -d` avvia anche `api`, che espone `/webhooks/youtube` (WebSub, PLAN §3) su `:8000`. Per riceverlo da YouTube serve un URL pubblico (Cloudflare Tunnel in produzione, `PUBLIC_BASE_URL` in `.env`), poi:

```bash
uv run clipper ingestion subscribe <channel_id>
```

`clipper ingestion renew` va schedulato periodicamente (ogni poche ore) per rinnovare le lease in scadenza; `clipper ingestion poll-rss <channel_id>` copre le notifiche perse (PLAN §3).

Il bot Telegram di review (PLAN §5) non parte con `docker compose up -d`: serve un `TELEGRAM_BOT_TOKEN` valido in `.env`, quindi va avviato a parte con `docker compose --profile bot up -d bot`, oppure in locale con `uv run clipper review run`.
