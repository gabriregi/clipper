"""Configurazione da variabili d'ambiente e `.env`.

I default sono sicuri: `DRY_RUN=true` e kill switch attivo. Non cambiarli qui.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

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
    s3_region: str = "auto"
    ollama_url: str = "http://localhost:11434"

    # Strumenti di sistema
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"

    # Diagnostica e log
    doctor_timeout_s: float = Field(default=3.0, gt=0)
    log_level: str = "INFO"
    log_json: bool = True

    config_dir: Path = Path("config")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
