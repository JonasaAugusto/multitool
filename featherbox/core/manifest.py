"""Manifesto de ferramenta (tool.toml). Lido sem importar nenhum código da ferramenta."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from featherbox_kit.handoff import KINDS

CATEGORIES = ("Mídia", "Dev", "Produtividade", "Segurança")
_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_ENTRY = re.compile(r"^[a-z_][a-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*$")


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class ToolManifest:
    id: str
    name: str
    description: str
    category: str
    entry: str  # "modulo:ClassePagina" relativo à pasta da ferramenta
    path: Path
    icon: str = "tool"  # nome de ícone embutido ou "icon.svg" na pasta
    keywords: tuple[str, ...] = ()
    output_types: tuple[str, ...] = ()  # ex.: "arquivo:png", "texto", "json", "tarefas"
    accepts: tuple[str, ...] = ()  # tipos de arquivo que a tela recebe de outra (receive_file)
    order: int = 100
    service: str = ""  # "modulo:ClasseServico" para trabalho em segundo plano
    tray_toggle: str = ""  # rótulo de liga/desliga no menu da bandeja (exige service)
    ai_model: str = ""  # "", "flash" ou "pro"
    params: dict[str, Any] = field(default_factory=dict)  # parâmetros pré-configuráveis


def load_manifest(folder: Path) -> ToolManifest:
    file = folder / "tool.toml"
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ManifestError(f"tool.toml ilegível: {error}") from error

    unknown = set(data) - (set(ToolManifest.__dataclass_fields__) - {"path"})
    if unknown:
        raise ManifestError(f"campos desconhecidos: {', '.join(sorted(unknown))}")
    missing = [k for k in ("id", "name", "description", "category", "entry") if not data.get(k)]
    if missing:
        raise ManifestError(f"campos obrigatórios ausentes: {', '.join(missing)}")
    if not _ID.match(data["id"]) or data["id"] != folder.name:
        raise ManifestError("id deve ser minúsculo e igual ao nome da pasta")
    for key in ("entry", "service"):
        if data.get(key) and not _ENTRY.match(data[key]):
            raise ManifestError(f"{key} deve ter o formato 'modulo:Classe'")
    if data.get("tray_toggle") and not data.get("service"):
        raise ManifestError("tray_toggle exige um service")
    if data.get("ai_model", "") not in ("", "flash", "pro"):
        raise ManifestError("ai_model deve ser 'flash' ou 'pro'")
    accepts = data.get("accepts", [])
    if not isinstance(accepts, list) or any(kind not in KINDS for kind in accepts):
        raise ManifestError(f"accepts deve ser uma lista com: {', '.join(KINDS)}")
    for key in ("keywords", "output_types", "accepts"):
        data[key] = tuple(data.get(key, ()))
    return ToolManifest(path=folder, **data)
