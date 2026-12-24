"""Locais em disco usados pelo app."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]


def install_dir() -> Path:
    """Pasta do executável (build) ou raiz do projeto (código-fonte)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return PACKAGE_DIR.parent


def default_data_dir() -> Path:
    override = os.environ.get("FEATHERBOX_DATA_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Featherbox"


@dataclass(frozen=True)
class AppPaths:
    root: Path

    @property
    def database(self) -> Path:
        return self.root / "featherbox.duckdb"

    @property
    def key_file(self) -> Path:
        return self.root / "chave-dados.dpapi"

    @property
    def credentials(self) -> Path:
        """Chaves e tokens cifrados."""
        return self.root / "chaves.sqlite3"

    @property
    def staging(self) -> Path:
        """Arquivos gerados e ainda não salvos (aparecem na Lixeira)."""
        return self.root / "staging"

    @property
    def temp(self) -> Path:
        """Intermediários de processamento; apagados ao fim da operação e na inicialização."""
        return self.root / "tmp"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def models(self) -> Path:
        """Modelos baixados sob demanda (ex.: Whisper)."""
        return self.root / "models"

    @property
    def extensions(self) -> Path:
        return self.root / "duckdb_extensions"

    @property
    def theme_cache(self) -> Path:
        return self.root / "tema"

    def ensure(self) -> AppPaths:
        for folder in (self.root, self.staging, self.temp, self.logs):
            folder.mkdir(parents=True, exist_ok=True)
        return self
