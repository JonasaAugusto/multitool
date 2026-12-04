"""Variáveis de ambiente e arquivo .env, tipadas com pydantic-settings."""

from __future__ import annotations

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from featherbox.core.paths import AppPaths, install_dir


class EnvConfig(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", env_file_encoding="utf-8")

    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_base_url: str = "https://api.deepseek.com"
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")


def load_env(paths: AppPaths) -> EnvConfig:
    # Arquivos posteriores têm precedência; variáveis de ambiente vencem ambos.
    return EnvConfig(_env_file=(install_dir() / ".env", paths.root / ".env"))
