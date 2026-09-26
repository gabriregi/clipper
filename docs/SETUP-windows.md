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

## 2. Memoria di WSL2

Docker Desktop gira dentro WSL2, che di default prende fino a metà della RAM. Con Ollama nativo ai container bastano pochi GB: create `%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=8GB
processors=4
```

e applicatelo con `wsl --shutdown`. Budget indicativo sui 32 GB:

| Componente | RAM |
|---|---|
| Windows + app | ~6 GB |
| WSL2: Postgres, Redis, MinIO | ≤ 8 GB (tetto), ~2 GB usati |
| Ollama, modello 14B quantizzato Q4 (es. `qwen2.5:14b`) | ~10 GB |
| faster-whisper `distil-large-v3` int8 su CPU | ~2 GB |
| Render FFmpeg (2 in parallelo) | ~2 GB |

Se la RAM non basta, passate a un modello 7–8B (~5 GB). Con una GPU NVIDIA, Ollama la usa da solo; per faster-whisper servono cuBLAS e cuDNN 9 per CUDA 12 (`uv pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`) e in `config/asr.yaml` `model: large-v3`, `device: cuda`, `compute_type: float16`.

## 3. Repository

```powershell
git config --global core.autocrlf false   # il repo usa LF (.gitattributes)
git clone <url> clipper; cd clipper
copy .env.example .env                    # DRY_RUN e KILL_SWITCH restano true
uv sync --all-extras
docker compose up -d                      # Ollama NON parte: usa quello nativo
ollama pull qwen2.5:14b-instruct          # modello di config/llm.yaml (~9 GB)
uv run clipper db upgrade
uv run python -c "from faster_whisper import download_model; download_model('distil-large-v3')"
uv run clipper doctor
```

Se preferite Ollama in container (senza GPU): `docker compose --profile ollama up -d`, dopo aver chiuso Ollama nativo, che usa la stessa porta 11434.

## 4. Avvio automatico

Docker Desktop: *Settings → General → Start Docker Desktop when you sign in*. Ollama si avvia al login da solo. I worker Python verranno registrati come attività pianificate o servizi quando esisteranno (WP-04, WP-20).
