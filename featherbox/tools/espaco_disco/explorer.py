"""Mostra um arquivo ou pasta no Explorer, selecionado, sem abrir nem executar o item."""

from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Callable

from .logic import DiskError, visible


def reveal(path: str, *, opener: Callable[[str], None] | None = None) -> None:
    """Abre a pasta que contém ``path`` com o item selecionado. ``opener`` troca o Explorer."""
    path = os.path.abspath(path)
    if not os.path.lexists(path):
        raise DiskError(f"{visible(path)} não existe mais ou não pode ser acessado.")
    if opener is None:
        if sys.platform != "win32":
            raise DiskError("Mostrar no Explorer só funciona no Windows.")
        opener = _select_in_explorer
    opener(path)


def _libraries():
    ole32, shell32 = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
    pointer, number = ctypes.c_void_p, ctypes.c_ulong
    ole32.CoInitialize.argtypes = (pointer,)
    ole32.CoTaskMemFree.argtypes = (pointer,)
    ole32.CoTaskMemFree.restype = None
    ole32.CoUninitialize.restype = None
    shell32.SHParseDisplayName.argtypes = (
        ctypes.c_wchar_p,
        pointer,
        ctypes.POINTER(pointer),
        number,
        pointer,
    )
    shell32.SHOpenFolderAndSelectItems.argtypes = (pointer, ctypes.c_uint, pointer, number)
    return ole32, shell32


def _select_in_explorer(path: str) -> None:
    """Pede ao Windows para selecionar o item.

    Não há linha de comando: em "explorer /select," uma vírgula no nome mudaria o sentido.
    """
    ole32, shell32 = _libraries()
    started = ole32.CoInitialize(None) >= 0  # negativo: a thread já usa COM de outro modo, e serve
    try:
        item = ctypes.c_void_p()
        result = shell32.SHParseDisplayName(path, None, ctypes.byref(item), 0, None)
        if result >= 0:
            try:
                result = shell32.SHOpenFolderAndSelectItems(item, 0, None, 0)
            finally:
                ole32.CoTaskMemFree(item)
        if result < 0:
            raise DiskError(f"O Explorer não conseguiu mostrar {visible(path)}.")
    finally:
        if started:
            ole32.CoUninitialize()
