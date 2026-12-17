# Setup su Windows (macchina di produzione, 32 GB di RAM)

La pipeline gira su un PC Windows: i servizi (Postgres, Redis, MinIO) in Docker Desktop, Ollama e il codice Python nativi su Windows. Motivazioni in `docs/decisions/0003-windows.md`.

## 1. Prerequisiti (PowerShell)

```powershell
winget install --id Git.Git
winget install --id Docker.DockerDesktop        # backend WSL2, riavvio richiesto
winget install --id Gyan.FFmpeg                 # build "full": include libass
winget install --id Ollama.Ollama
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Chiudete e riaprite il terminale perché il `PATH` si aggiorni, poi verificate con `ffmpeg -filters | findstr subtitles`.

## 2. GPU e memoria (RTX 5070 da 18 GB di VRAM, 32 GB di RAM)

Driver NVIDIA recente (serie 570 o successiva, necessaria per le schede Blackwell): `nvidia-smi` deve mostrare la scheda.

Docker Desktop gira dentro WSL2, che di default prende fino a metà della RAM. Ai container (Postgres, Redis, MinIO) bastano pochi GB: create `%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=6GB
processors=4
```

e applicatelo con `wsl --shutdown`. Budget indicativo:

| Componente | VRAM (18 GB) | RAM (32 GB) |
|---|---|---|
| Windows + app | ~1 GB | ~6 GB |
| WSL2: Postgres, Redis, MinIO | — | ≤ 6 GB (tetto), ~2 GB usati |
| faster-whisper `large-v3-turbo` float16 | ~1,6 GB | ~1 GB |
| Ollama `qwen3.6:35b-a3b-coding` (MoE, ~3B attivi) | il resto, ~15 GB | la parte che non entra in VRAM |
| Render FFmpeg (2 in parallelo) | — | ~2 GB |

Controllate con `ollama ps` quanta parte del modello sta in GPU (colonna PROCESSOR, es. `85%/15% GPU/CPU`). Essendo un MoE con ~3B parametri attivi, anche la parte in RAM resta veloce. Per ridurre la VRAM del contesto, nelle variabili d'ambiente di Windows: `OLLAMA_FLASH_ATTENTION=1` e `OLLAMA_KV_CACHE_TYPE=q8_0`, poi riavviate Ollama.

ASR e LLM condividono la scheda: il worker ASR carica Whisper all'avvio (1,6 GB) e Ollama si adatta alla VRAM libera quando carica il modello. La coda (WP-04) limiterà i job GPU concorrenti.

## 3. Repository

```powershell
git config --global core.autocrlf false   # il repo usa LF (.gitattributes)
git clone <url> clipper; cd clipper
copy .env.example .env                    # DRY_RUN e KILL_SWITCH restano true
uv sync --all-extras                      # include l'extra gpu: cuBLAS e cuDNN per CUDA 12
docker compose up -d                      # Ollama NON parte: usa quello nativo
ollama pull qwen3.6:35b-a3b-coding        # modello di config/llm.yaml (già scaricato)
uv run clipper db upgrade
uv run python -c "from faster_whisper import download_model; download_model('large-v3-turbo'); download_model('distil-large-v3')"
uv run clipper doctor                     # la riga gpu deve dire "CUDA ok per l'ASR"
```

Se preferite Ollama in container (senza GPU): `docker compose --profile ollama up -d`, dopo aver chiuso Ollama nativo, che usa la stessa porta 11434.

## 4. Avvio automatico

Docker Desktop: *Settings → General → Start Docker Desktop when you sign in*. Ollama si avvia al login da solo. I worker Python verranno registrati come attività pianificate o servizi quando esisteranno (WP-04, WP-20).

## 5. Batch notturno (`clipper batch`, ADR 0020)

Una cartella con i vostri video; ogni ora il PC prende quelli nuovi e ne fa le clip (6 per video, 25–35 s, `config/batch.yaml`), uno alla volta. Prima di schedularlo, un run a mano:

```powershell
uv run clipper batch "D:\Video\da-clippare" --list   # cosa verrebbe processato
uv run clipper batch "D:\Video\da-clippare"          # clip in clips\<video>__<hash>\
```

Poi l'attività pianificata (da PowerShell, nella cartella del repo, senza privilegi di amministratore):

```powershell
.\scripts\windows\install-batch-task.ps1 -Inbox "D:\Video\da-clippare"                          # ogni ora
.\scripts\windows\install-batch-task.ps1 -Inbox "D:\Video\da-clippare" -Start "23:00" -Hours 8  # solo di notte
Start-ScheduledTask -TaskName clipper-batch        # prova subito
.\scripts\windows\install-batch-task.ps1 -Remove                                                  # rimuove
```

- L'attività gira solo con l'utente connesso (serve Ollama, che parte al login) e non parte se il run precedente è ancora in corso.
- Il PC non deve andare in sospensione: *Impostazioni → Sistema → Alimentazione → Sospensione: Mai* (oppure `powercfg /change standby-timeout-ac 0`).
- Log: `logs\batch-<data>_<ora>.log` (tenuti 14 giorni). Stato dei video: `clipper batch <cartella> --list`.
- Se Ollama non risponde il run non fa nulla e riprova l'ora dopo; un video che fallisce 3 volte viene lasciato stare (`--retry-failed` per riprovarlo).

## 6. Pubblicazione automatica su Instagram (`clipper publish`, ADR 0024)

Serve un account Instagram **professionale** (Creator o Business). Una volta sola:

1. Su [developers.facebook.com](https://developers.facebook.com/apps) → *Crea app* → caso d'uso **Gestire messaggi e contenuti su Instagram** (Instagram API) → tipo *Business*. L'app resta in modalità sviluppo: basta per pubblicare sul **tuo** account.
2. Nell'app: *Instagram* → **API setup with Instagram login** → *Genera token di accesso* → *Aggiungi account* e accedi con il tuo Instagram. Se chiede di accettare un invito da tester: nell'app Instagram *Impostazioni → App e siti web → Inviti da tester*. Le autorizzazioni devono includere `instagram_business_basic` e `instagram_business_content_publish`.
3. Copia il token e collegalo (finisce in `%UserProfile%\.clipper\instagram.json`, fuori dal repo; si rinnova da solo):
   ```powershell
   uv run clipper auth instagram "<token>"
   ```

Prova senza pubblicare nulla (default: `DRY_RUN=true`, kill switch attivo):

```powershell
uv run clipper publish run      # mette in coda le clip di clips\ (o --clips test_mio6)
uv run clipper publish status   # prossimi post con orario
```

Per pubblicare davvero: in `.env` `DRY_RUN=false`, poi `uv run clipper publish kill-switch off`, poi un `publish run` a mano quando è arrivata l'ora del primo post e controlla il Reel su Instagram. Se va, attiva il giro automatico ogni 15 minuti:

```powershell
.\scripts\windows\install-publish-task.ps1
```

- Emergenza: `uv run clipper publish kill-switch on` blocca subito ogni post.
- Orari e post al giorno: `config/publishing.yaml` (10 al giorno tra le 08 e le 23 = uno ogni 90 minuti).
- Un post rimasto "da verificare" (PC spento durante la pubblicazione) non viene ripubblicato da solo: controlla su Instagram e, se manca, `uv run clipper publish requeue <id>`.
- Log: `logs\publish-<data>.log`.

