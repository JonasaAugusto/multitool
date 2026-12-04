"""Divisão e junção de PDFs, sem Qt. Os originais são abertos só para leitura."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SPLIT_MODES = ("paginas", "intervalos", "extrair", "blocos")
MAX_INPUT_BYTES = 500 * 1024 * 1024
MAX_OUTPUT_FILES = 2000
_RANGE = re.compile(r"^(\d*)\s*(-?)\s*(\d*)$")


class PdfError(ValueError):
    pass


class PasswordError(PdfError):
    pass


@dataclass(frozen=True)
class PdfSource:
    path: Path
    pages: int
    encrypted: bool
    password: str = ""

    def __repr__(self) -> str:  # a senha nunca aparece em logs ou erros
        return f"PdfSource({self.path.name!r}, pages={self.pages})"


@dataclass(frozen=True)
class Output:
    name: str
    data: bytes
    files: int
    pages: int


def _open(path: Path, password: str) -> tuple[Any, bool]:
    from pypdf import PasswordType, PdfReader

    path = Path(path)
    try:
        if path.stat().st_size > MAX_INPUT_BYTES:
            raise PdfError(f"{path.name}: arquivo grande demais (limite de 500 MB).")
        reader = PdfReader(path, strict=False)
        encrypted = reader.is_encrypted
        if encrypted and reader.decrypt(password) == PasswordType.NOT_DECRYPTED:
            raise PasswordError(
                f"{path.name}: " + ("senha incorreta." if password else "protegido por senha.")
            )
        if not len(reader.pages):
            raise PdfError(f"{path.name}: o PDF não tem páginas.")
    except PdfError:
        raise
    except Exception as error:  # PDFs malformados geram exceções variadas no pypdf
        raise PdfError(f"{path.name}: não é um PDF válido ou está corrompido.") from error
    return reader, encrypted


def inspect(path: Path, password: str = "") -> PdfSource:
    reader, encrypted = _open(path, password)
    return PdfSource(Path(path), len(reader.pages), encrypted, password if encrypted else "")


def _write(writer: Any) -> bytes:
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def merge(sources: Sequence[PdfSource], name: str = "unido.pdf") -> Output:
    from pypdf import PdfWriter

    if len(sources) < 2:
        raise PdfError("Adicione pelo menos dois PDFs para juntar.")
    writer = PdfWriter()
    for source in sources:
        reader, _ = _open(source.path, source.password)
        try:
            writer.append(reader)
        except Exception as error:
            raise PdfError(f"{source.path.name}: não foi possível juntar este PDF.") from error
    total = len(writer.pages)
    try:
        data = _write(writer)
    except Exception as error:
        raise PdfError("Não foi possível gerar o PDF final.") from error
    return Output(name, data, 1, total)


def parse_ranges(text: str, total: int) -> list[list[int]]:
    """ "1-3, 5, 8-" -> [[0, 1, 2], [4], [7, ..., total-1]]. Páginas começam em 1."""
    groups: list[list[int]] = []
    for part in re.split(r"[,;]", text):
        part = part.strip()
        if not part:
            continue
        match = _RANGE.match(part)
        if not match or not (match[1] or match[3]) or (not match[2] and match[3] and match[1]):
            raise PdfError(f'Intervalo inválido: "{part}". Exemplo: 1-3, 5, 8-')
        if match[2]:
            first = int(match[1]) if match[1] else 1
            last = int(match[3]) if match[3] else total
        else:
            first = last = int(match[1] or match[3])
        if first < 1 or last > total or first > total:
            raise PdfError(f'"{part}" está fora do documento (1 a {total}).')
        if first > last:
            raise PdfError(f'"{part}": o início é maior que o fim.')
        groups.append(list(range(first - 1, last)))
    if not groups:
        raise PdfError("Informe as páginas, por exemplo: 1-3, 5, 8-")
    return groups


def _label(pages: list[int]) -> str:
    if len(pages) == 1:
        return f"p{pages[0] + 1}"
    return f"p{pages[0] + 1}-{pages[-1] + 1}"


def plan(total: int, mode: str, ranges: str = "", block: int = 1) -> list[list[int]]:
    """Grupos de páginas (base 0); cada grupo vira um arquivo."""
    if mode == "paginas":
        return [[index] for index in range(total)]
    if mode == "blocos":
        if block < 1:
            raise PdfError("O tamanho do bloco deve ser de pelo menos 1 página.")
        return [list(range(i, min(i + block, total))) for i in range(0, total, block)]
    if mode == "intervalos":
        return parse_ranges(ranges, total)
    if mode == "extrair":
        return [[page for group in parse_ranges(ranges, total) for page in group]]
    raise PdfError("Modo de divisão inválido.")


def split(source: PdfSource, mode: str, ranges: str = "", block: int = 1) -> Output:
    from pypdf import PdfWriter

    reader, _ = _open(source.path, source.password)
    groups = plan(len(reader.pages), mode, ranges, block)
    if len(groups) > MAX_OUTPUT_FILES:
        raise PdfError(f"A divisão geraria mais de {MAX_OUTPUT_FILES} arquivos.")
    stem = source.path.stem[:80]
    width = len(str(len(groups)))

    def build(pages: list[int]) -> bytes:
        writer = PdfWriter()
        try:
            for index in pages:
                writer.add_page(reader.pages[index])
            return _write(writer)
        except Exception as error:
            raise PdfError("Não foi possível copiar as páginas deste PDF.") from error

    total = sum(len(g) for g in groups)
    if len(groups) == 1:
        label = "extraido" if mode == "extrair" else _label(groups[0])
        return Output(f"{stem}-{label}.pdf", build(groups[0]), 1, total)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for number, pages in enumerate(groups, 1):
            # O número na frente mantém a ordem e evita nomes repetidos.
            archive.writestr(f"{number:0{width}d}-{stem}-{_label(pages)}.pdf", build(pages))
    return Output(f"{stem}-dividido.zip", buffer.getvalue(), len(groups), total)
