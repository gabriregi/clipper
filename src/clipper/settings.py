"""Configurazione da variabili d'ambiente e `.env`.

I default sono sicuri: `DRY_RUN=true` e kill switch attivo. Non cambiarli qui.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8-sig",  # tollera il BOM del Blocco note di Windows
        extra="ignore",
    )

    # Sicurezza del publishing
    dry_run: bool = True
    kill_switch: bool = True

    # Servizi
    database_url: str = "postgresql+psycopg://clipper:clipper@localhost:5432/clipper"
    redis_url: str = "redis://localhost:6379/0"
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: SecretStr = SecretStr("minioadmin")
    s3_bucket: str = "clipper"
    s3_region: str = "us-east-1"  # "auto" per Cloudflare R2
    ollama_url: str = "http://localhost:11434"
    ollama_model: str | None = None  # se impostato, sostituisce `model` di config/llm.yaml

    # Ingestion (WP-06): quota gratuita di YouTube Data API, e URL pubblico del webhook
    # (Cloudflare Tunnel in produzione, PLAN §3) usato per costruire hub.callback.
    youtube_api_key: str = ""
    public_base_url: str = "http://localhost:8000"

    # Bot Telegram di review (WP-12): token del bot e chat dove postare le card.
    telegram_bot_token: str = ""
    telegram_review_chat_id: int = 0

    # Strumenti di sistema
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"

    # Diagnostica e log
    doctor_timeout_s: float = Field(default=3.0, gt=0)
    log_level: str = "INFO"
    log_json: bool = True

    config_dir: Path = Path("config")
    # Token dei social e altri segreti generati sul PC: fuori dal repository (ADR 0024).
    clipper_home: Path = Path.home() / ".clipper"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def load_yaml_config(name: str, config_dir: Path | None = None) -> dict[str, Any]:
    """Legge `config/<name>.yaml`; soglie, pesi e limiti stanno lì, non nel codice."""
    directory = config_dir if config_dir is not None else get_settings().config_dir
    path = directory / f"{name}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: atteso un mapping YAML")
    return data
