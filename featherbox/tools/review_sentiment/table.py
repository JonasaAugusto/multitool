"""Leitura e gravação de CSV, só com a biblioteca padrão."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from .logic import UNCLASSIFIED, InputError, Report, show_number

MAX_BYTES = 5_000_000
MAX_ROWS = 20_000  # linhas do arquivo, contando as vazias
MAX_COLUMNS = 200
_DELIMITERS = ";,\t"
_SAMPLE = 200  # linhas usadas para achar o separador
_NAMES = {";": "ponto e vírgula", ",": "vírgula", "\t": "tabulação"}
_NUMBER = re.compile(r"[+-]?\d+(?:[.,]\d+)*%?")
_FORMULA = ("=", "+", "-", "@", "＝", "＋", "－", "＠")


class TableError(InputError):
    pass


@dataclass(frozen=True)
class Table:
    """As células como estão no arquivo. ``header`` é None quando a primeira linha já é dado."""

    header: tuple[str, ...] | None
    rows: tuple[tuple[str, ...], ...]
    notes: tuple[str, ...] = ()  # o que o usuário precisa conferir

    @property
    def columns(self) -> tuple[str, ...]:
        """Nome de cada coluna para mostrar; sem nome, "Coluna 2"."""
        header = self.header or ()
        width = max(len(header), *map(len, self.rows), 1) if self.rows else len(header)
        named = [" ".join(name.split()) for name in header] + [""] * (width - len(header))
        return tuple(name or f"Coluna {n}" for n, name in enumerate(named, 1))

    def suggested(self) -> int:
        """A coluna com mais texto, contada a partir de 0."""
        sizes = [0] * len(self.columns)
        for row in self.rows:
            for index, cell in enumerate(row):
                sizes[index] += len(cell.strip())
        return max(range(len(sizes)), key=sizes.__getitem__)

    def select(self, column: int) -> Selection:
        """Os comentários de uma coluna; célula vazia não vira comentário, mas não some."""
        found = [
            (index, row[column])
            for index, row in enumerate(self.rows)
            if column < len(row) and row[column].strip()
        ]
        return Selection(self, tuple(cell for _, cell in found), tuple(index for index, _ in found))


@dataclass(frozen=True)
class Selection:
    table: Table
    reviews: tuple[str, ...]
    lines: tuple[int, ...]  # posição de cada comentário em table.rows

    @property
    def empty(self) -> int:
        """Linhas sem comentário: não são enviadas e saem na exportação como estão."""
        return len(self.table.rows) - len(self.lines)


# -- leitura -------------------------------------------------------------------
def load(path: Path, *, header: bool = True) -> Table:
    """Lê o arquivo sem trazer para a memória um grande demais."""
    with Path(path).open("rb") as file:
        return read(file.read(MAX_BYTES + 1), header=header)


def read(data: bytes, *, header: bool = True) -> Table:
    """CSV em UTF-8 ou Windows-1252, separado por ponto e vírgula, vírgula ou tabulação.

    Nada é cortado: o que não cabe ou não dá para ler sem dúvida levanta ``TableError``.
    """
    if len(data) > MAX_BYTES:
        raise TableError("O arquivo passa de 5 MB. Divida-o em partes.")
    text, notes = _decode(data)
    if not text.strip():
        raise TableError("O arquivo está vazio.")
    csv.field_size_limit(max(csv.field_size_limit(), MAX_BYTES))
    hint = re.match(r"sep=([;,\t])(?:\r\n|\r|\n)", text)  # linha que o Excel usa; não é dado
    if hint:
        text = text[hint.end() :]
    delimiter = hint[1] if hint else _delimiter(text)
    if delimiter is None:
        notes.append("Só uma coluna foi encontrada: cada linha é um comentário inteiro.")
        delimiter = next((char for char in "\x1f\x1e\x1d\x1c" if char not in text), None)
        if delimiter is None:
            raise TableError("O arquivo tem caracteres de controle e não parece um CSV.")
    else:
        notes.append(f"Separador: {_NAMES[delimiter]}.")
    rows = []
    for row in _rows(text, delimiter):
        if len(rows) > MAX_ROWS:
            raise TableError(f"O arquivo passa de {show_number(MAX_ROWS)} linhas. Divida-o.")
        if len(row) > MAX_COLUMNS:
            raise TableError(f"O arquivo passa de {MAX_COLUMNS} colunas.")
        rows.append(tuple(row))
    names = rows.pop(0) if header and rows else None
    if not any(cell.strip() for row in rows for cell in row):
        raise TableError(
            "Só há uma linha no arquivo, e ela foi lida como cabeçalho. Se ela já é um "
            "comentário, diga que o arquivo não tem cabeçalho."
            if header
            else "O arquivo não tem nenhum texto."
        )
    if names is not None and _doubtful(names):
        notes.append("A primeira linha não parece um cabeçalho: confira, porque ela não é enviada.")
    return Table(names, tuple(rows), tuple(notes))


def _decode(data: bytes) -> tuple[str, list[str]]:
    if data.startswith((b"PK\x03\x04", b"\xd0\xcf\x11\xe0")):
        raise TableError("Isto é uma planilha, não um CSV. No Excel, use Salvar como, CSV UTF-8.")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in data:
        raise TableError("O arquivo é binário ou está em UTF-16. Salve-o como CSV UTF-8.")
    try:
        return data.decode("utf-8-sig"), []
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp1252"), ["Lido como Windows-1252: confira os acentos na amostra."]
    except UnicodeDecodeError:
        raise TableError("O arquivo não está em UTF-8 nem em Windows-1252.") from None


def _rows(text: str, delimiter: str) -> Iterator[list[str]]:
    # strict: aspas que não fecham juntariam vários comentários num só, sem aviso.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        yield from reader
    except csv.Error:
        raise TableError(
            f"Há aspas sem fechar ou fora do lugar perto da linha {reader.line_num}. Corrija o "
            "arquivo ou exporte-o de novo como CSV."
        ) from None


def _delimiter(text: str) -> str | None:
    """O separador que dá o mesmo número de colunas do cabeçalho em mais linhas."""
    best, chosen, broken = (0.5, 1), None, None
    for delimiter in _DELIMITERS:
        widths: list[int] = []
        try:
            for row in islice(_rows(text, delimiter), _SAMPLE):
                if row:
                    widths.append(len(row))
        except TableError as error:
            if widths and widths[0] > 1:
                broken = broken or error
            continue
        score = (widths.count(widths[0]) / len(widths), widths[0]) if widths else (0.0, 0)
        if score[1] > 1 and score > best:
            best, chosen = score, delimiter
    if chosen is None and broken is not None:
        raise broken
    return chosen


def _doubtful(names: tuple[str, ...]) -> bool:
    cells = [name.strip() for name in names]
    return (
        any(len(cell) > 50 or _NUMBER.fullmatch(cell) for cell in cells)
        or not any(cells)
        or (len(cells) == 1 and len(cells[0].split()) > 3)
    )


# -- gravação ------------------------------------------------------------------
def write(report: Report, source: Selection | None = None) -> bytes:
    """CSV para o Excel em português: UTF-8 com BOM e ponto e vírgula.

    Com ``source``, todas as linhas e colunas do arquivo, na ordem, mais "sentimento" e "temas".
    Sem ele: número, comentário, sentimento e temas. Célula que a planilha leria como fórmula
    recebe um apóstrofo na frente; o resto do texto não muda.
    """
    themes: dict[int, dict[str, None]] = {}
    for theme in (*report.positives, *report.negatives):
        for number in theme.ids:
            themes.setdefault(number, {})[theme.name] = None
    found = [
        (label or UNCLASSIFIED, " | ".join(themes.get(number, ())))
        for number, label in enumerate(report.labels, 1)
    ]
    if source is None:
        header = ["id", "comentario", "sentimento", "temas"]
        rows = [
            [str(number), review, *result]
            for number, (review, result) in enumerate(zip(report.reviews, found, strict=True), 1)
        ]
    else:
        if source.reviews != report.reviews:
            raise ValueError("O relatório não é deste arquivo.")
        columns = source.table.columns
        names = [*(source.table.header or ())]
        names += columns[len(names) :]
        header = [*names, _unused("sentimento", columns), _unused("temas", columns)]
        results = dict(zip(source.lines, found, strict=True))
        rows = [
            [*row, *[""] * (len(columns) - len(row)), *results.get(index, (UNCLASSIFIED, ""))]
            for index, row in enumerate(source.table.rows)
        ]
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerows([_safe(cell) for cell in row] for row in (header, *rows))
    return buffer.getvalue().encode("utf-8-sig", "replace")


def _unused(name: str, columns: tuple[str, ...]) -> str:
    taken = {column.casefold() for column in columns}
    result, number = name, 2
    while result in taken:
        result, number = f"{name} {number}", number + 1
    return result


def _safe(cell: str) -> str:
    """Um número com sinal fica como está: a planilha não o executa."""
    if cell[:1] in ("\t", "\r", "\n") or cell.lstrip().startswith(_FORMULA):
        return cell if _NUMBER.fullmatch(cell) else "'" + cell
    return cell
