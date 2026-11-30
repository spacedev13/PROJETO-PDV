from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuração explícita; arquivos .env não são carregados."""

    model_config = SettingsConfigDict(env_prefix="PDV_", env_file=None, extra="ignore")

    database_url: str = "sqlite:///./data/pdv.db"
    data_dir: Path = Path("./data")
    database_pool_size: int = Field(default=8, ge=1, le=32)
    database_max_overflow: int = Field(default=8, ge=0, le=32)
    database_connect_timeout_seconds: int = Field(default=5, ge=1, le=30)
    postgres_dump_binary: str = "pg_dump"
    postgres_restore_binary: str = "pg_restore"
    postgres_tools_container: str | None = None
    cookie_name: str = "pdv_session"
    secure_cookies: bool = False
    trusted_proxy_ips: str = ""
    session_idle_hours: int = Field(default=8, ge=1, le=24)
    session_absolute_hours: int = Field(default=24, ge=1, le=72)
    request_body_max_bytes: int = Field(default=131_072, ge=1_024, le=2_000_000)
    product_image_max_bytes: int = Field(default=5_000_000, ge=100_000, le=10_000_000)
    allowed_origins: str = "http://localhost:8080,http://127.0.0.1:8080"
    internet_probe_url: str = "https://www.gstatic.com/generate_204"
    internet_probe_timeout_seconds: int = Field(default=2, ge=1, le=10)
    internet_probe_cache_seconds: int = Field(default=5, ge=1, le=60)
    app_name: str = "PDV Restaurante"

    @property
    def origin_set(self) -> set[str]:
        return {
            origin.strip().rstrip("/")
            for origin in self.allowed_origins.split(",")
            if origin.strip()
        }


settings = Settings()
