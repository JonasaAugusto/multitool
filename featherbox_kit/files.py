"""Erro comum de arquivos."""

from __future__ import annotations


class FileError(Exception):
    """Falha ao criar, ler ou salvar um arquivo. A mensagem pode ser mostrada ao usuário."""
