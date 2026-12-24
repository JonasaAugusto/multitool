"""Conferência que o instalador faz antes de trocar a versão em uso pela nova.

``Featherbox.exe --conferir-instalacao`` carrega o que o app precisa para abrir e responde só pelo
código de saída: 0 se está tudo certo, 1 se falta algo. Não abre janela, não usa a rede e não cria
nem lê os dados do usuário. Uma caixa de erro aqui deixaria o instalador parado, por isso não há.
"""

from __future__ import annotations

import os
from collections.abc import Callable


def _window_library() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QLibraryInfo, QPluginLoader
    from PySide6.QtWidgets import QApplication, QWidget

    # Antes de criar o aplicativo: sem o plugin, o Qt mostra uma caixa e fica esperando o clique.
    # O offscreen é o desta conferência; o windows, o do app de verdade.
    plugins = QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)
    for name in ("qoffscreen", "qwindows") if os.name == "nt" else ():
        if not QPluginLoader(f"{plugins}/platforms/{name}.dll").load():
            raise RuntimeError("plugin de janelas")
    application = QApplication.instance() or QApplication(["featherbox"])
    QWidget().deleteLater()
    application.processEvents()


def _databases() -> None:
    import sqlite3

    import duckdb

    for connection in (duckdb.connect(":memory:"), sqlite3.connect(":memory:")):
        try:
            if connection.execute("SELECT 40 + 2").fetchone() != (42,):
                raise RuntimeError("banco")
        finally:
            connection.close()


def _encryption() -> None:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

    cipher = ChaCha20Poly1305(bytes(32))
    if cipher.decrypt(bytes(12), cipher.encrypt(bytes(12), b"ok", None), None) != b"ok":
        raise RuntimeError("criptografia")


def _tools() -> None:
    from featherbox.core.registry import ToolRegistry

    registry = ToolRegistry()
    if registry.errors or not registry.manifests:
        raise RuntimeError("ferramentas")


def _app() -> None:
    import featherbox.app  # noqa: F401  só carregar já acusa módulo que falta


PARTS: tuple[Callable[[], None], ...] = (_window_library, _databases, _encryption, _tools, _app)


def run() -> int:
    try:
        for part in PARTS:
            part()
    except (Exception, SystemExit):
        return 1
    return 0
