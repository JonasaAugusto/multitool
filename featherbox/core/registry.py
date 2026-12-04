"""Descoberta automática de ferramentas e importação tardia."""

from __future__ import annotations

import importlib
from pathlib import Path

from loguru import logger

from featherbox.core.manifest import CATEGORIES, ManifestError, ToolManifest, load_manifest
from featherbox.core.paths import PACKAGE_DIR

TOOLS_PACKAGE = "featherbox.tools"


class ToolRegistry:
    def __init__(self, tools_dir: Path | None = None, package: str = TOOLS_PACKAGE) -> None:
        self.tools_dir = Path(tools_dir) if tools_dir else PACKAGE_DIR / "tools"
        self.package = package
        self.manifests: dict[str, ToolManifest] = {}
        self.errors: dict[str, str] = {}
        self.discover()

    def discover(self) -> None:
        self.manifests.clear()
        self.errors.clear()
        found: list[ToolManifest] = []
        for folder in sorted(self.tools_dir.iterdir() if self.tools_dir.is_dir() else []):
            if folder.name.startswith(("_", ".")) or not (folder / "tool.toml").is_file():
                continue
            try:
                found.append(load_manifest(folder))
            except (ManifestError, TypeError) as error:
                # Uma ferramenta quebrada não pode derrubar o app.
                self.errors[folder.name] = str(error)
                logger.error("Ferramenta ignorada ({}): {}", folder.name, error)
        for manifest in sorted(found, key=lambda m: (m.order, m.name.casefold())):
            self.manifests[manifest.id] = manifest

    def get(self, tool_id: str) -> ToolManifest:
        return self.manifests[tool_id]

    def by_category(self) -> list[tuple[str, list[ToolManifest]]]:
        groups: dict[str, list[ToolManifest]] = {}
        for manifest in self.manifests.values():
            groups.setdefault(manifest.category, []).append(manifest)
        known = [c for c in CATEGORIES if c in groups]
        extra = sorted(c for c in groups if c not in CATEGORIES)
        return [(category, groups[category]) for category in known + extra]

    def load_class(self, tool_id: str, spec: str) -> type:
        """Importa só agora o módulo indicado por 'modulo:Classe'."""
        module_name, class_name = spec.split(":", 1)
        module = importlib.import_module(f"{self.package}.{tool_id}.{module_name}")
        return getattr(module, class_name)

    def page_class(self, tool_id: str) -> type:
        return self.load_class(tool_id, self.get(tool_id).entry)

    def service_class(self, tool_id: str) -> type:
        return self.load_class(tool_id, self.get(tool_id).service)
