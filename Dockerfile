# Immagine per il servizio `api` (endpoint WebSub, PLAN §3). Non ancora costruita/verificata
# in questa sessione (Docker non è disponibile qui): da controllare al primo `docker compose up`.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9.1 /uv /uvx /usr/local/bin/

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY . .
RUN uv sync --frozen --no-dev

EXPOSE 8000
CMD ["uv", "run", "uvicorn", "clipper.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
