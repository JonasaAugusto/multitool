"""Comparação de texto, JSON e imagens, sem Qt."""

from __future__ import annotations

import difflib
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from featherbox.core import images

MAX_TEXT_BYTES = 5 * 1024 * 1024
MAX_LINES = 20_000
MAX_PIXELS = 40_000_000
PREVIEW_SIZE = 900
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DiffError(ValueError):
    pass


def read_text(path: Path) -> str:
    """Lê um arquivo de texto (UTF-8, UTF-16 com BOM ou Windows-1252)."""
    try:
        if path.stat().st_size > MAX_TEXT_BYTES:
            raise DiffError("Arquivo grande demais (limite de 5 MB).")
        data = path.read_bytes()
    except OSError as error:
        raise DiffError(f"Não foi possível ler o arquivo: {error.strerror or error}") from error
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as error:
            raise DiffError("Texto UTF-16 inválido.") from error
    if b"\x00" in data:
        raise DiffError("O arquivo parece binário, não texto.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


# -- texto ------------------------------------------------------------------
@dataclass(frozen=True)
class Row:
    kind: str  # equal | changed | removed | added
    left_no: int | None
    left: str
    right_no: int | None
    right: str


@dataclass(frozen=True)
class TextDiff:
    rows: list[Row]
    added: int
    removed: int
    changed: int
    only_line_endings: bool = False

    @property
    def equal(self) -> bool:
        return not (self.added or self.removed or self.changed)


def _key(line: str, ignore_space: bool, ignore_case: bool) -> str:
    if ignore_space:
        line = " ".join(line.split())
    return line.casefold() if ignore_case else line


def text_diff(
    left: str, right: str, *, ignore_space: bool = False, ignore_case: bool = False
) -> TextDiff:
    a, b = left.splitlines(), right.splitlines()
    if len(a) > MAX_LINES or len(b) > MAX_LINES:
        raise DiffError(f"Limite de {MAX_LINES} linhas por texto.")
    matcher = difflib.SequenceMatcher(
        None,
        [_key(line, ignore_space, ignore_case) for line in a],
        [_key(line, ignore_space, ignore_case) for line in b],
        autojunk=False,
    )
    rows: list[Row] = []
    counts = {"added": 0, "removed": 0, "changed": 0}
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        for offset in range(max(i2 - i1, j2 - j1)):
            i, j = i1 + offset, j1 + offset
            has_left, has_right = i < i2, j < j2
            if tag == "equal":
                kind = "equal"
            elif has_left and has_right:
                kind = "changed"
            else:
                kind = "removed" if has_left else "added"
            if kind != "equal":
                counts[kind] += 1
            rows.append(
                Row(
                    kind,
                    i + 1 if has_left else None,
                    a[i] if has_left else "",
                    j + 1 if has_right else None,
                    b[j] if has_right else "",
                )
            )
    endings = left != right and a == b
    return TextDiff(rows, only_line_endings=endings, **counts)


def context_rows(rows: list[Row], context: int = 3) -> list[Row | None]:
    """Só as diferenças e algumas linhas ao redor; None marca um trecho omitido."""
    keep: set[int] = set()
    for index, row in enumerate(rows):
        if row.kind != "equal":
            keep.update(range(max(0, index - context), min(len(rows), index + context + 1)))
    result: list[Row | None] = []
    previous = -1
    for index in sorted(keep):
        if index != previous + 1:
            result.append(None)
        result.append(rows[index])
        previous = index
    if keep and previous != len(rows) - 1:
        result.append(None)
    return result


def unified(left: str, right: str, name_left: str = "A", name_right: str = "B") -> str:
    """Diff unificado do texto original (não aplica as opções de ignorar)."""
    lines: list[str] = []
    diff = difflib.unified_diff(
        left.splitlines(keepends=True), right.splitlines(keepends=True), name_left, name_right
    )
    for line in diff:
        if line.endswith(("\n", "\r")):
            lines.append(line.rstrip("\r\n") + "\n")
        else:
            lines.append(line + "\n\\ No newline at end of file\n")
    return "".join(lines)


# -- JSON -------------------------------------------------------------------
@dataclass(frozen=True)
class Change:
    path: str
    kind: str  # added | removed | changed
    left: Any = None
    right: Any = None


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'chave repetida "{key}"')
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"valor não permitido em JSON: {name}")


def parse_json(text: str, label: str) -> Any:
    if not text.strip():
        raise DiffError(f"JSON {label} está vazio.")
    try:
        return json.loads(
            text.lstrip("﻿"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as error:
        raise DiffError(
            f"JSON {label} inválido: linha {error.lineno}, coluna {error.colno} ({error.msg})."
        ) from error
    except ValueError as error:
        raise DiffError(f"JSON {label} inválido: {error}.") from error
    except RecursionError as error:
        raise DiffError(f"JSON {label} aninhado demais.") from error


def _canonical(value: Any) -> str:
    """Representação comparável, indiferente à ordem de chaves e de listas."""
    if isinstance(value, dict):
        items = (f"{json.dumps(k)}:{_canonical(v)}" for k, v in sorted(value.items()))
        return "{" + ",".join(items) + "}"
    if isinstance(value, list):
        return "[" + ",".join(sorted(_canonical(v) for v in value)) + "]"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return json.dumps(value)


def _child(path: str, key: str) -> str:
    return f"{path}.{key}" if _IDENTIFIER.match(key) else f"{path}[{json.dumps(key)}]"


def _kind_of(value: Any) -> type:
    if isinstance(value, bool):
        return bool
    return float if isinstance(value, int | float) else type(value)


def _walk(path: str, left: Any, right: Any, ignore_order: bool, out: list[Change]) -> None:
    if _kind_of(left) is not _kind_of(right):
        out.append(Change(path, "changed", left, right))
    elif isinstance(left, dict):
        for key in left:
            if key in right:
                _walk(_child(path, key), left[key], right[key], ignore_order, out)
            else:
                out.append(Change(_child(path, key), "removed", left=left[key]))
        for key in right:
            if key not in left:
                out.append(Change(_child(path, key), "added", right=right[key]))
    elif isinstance(left, list):
        if ignore_order:
            _unordered(path, left, right, out)
            return
        for index in range(max(len(left), len(right))):
            item = f"{path}[{index}]"
            if index >= len(right):
                out.append(Change(item, "removed", left=left[index]))
            elif index >= len(left):
                out.append(Change(item, "added", right=right[index]))
            else:
                _walk(item, left[index], right[index], ignore_order, out)
    elif left != right:
        out.append(Change(path, "changed", left, right))


def _unordered(path: str, left: list, right: list, out: list[Change]) -> None:
    available: dict[str, list[int]] = {}
    for index, value in enumerate(right):
        available.setdefault(_canonical(value), []).append(index)
    matched: set[int] = set()
    for index, value in enumerate(left):
        found = available.get(_canonical(value))
        if found:
            matched.add(found.pop(0))
        else:
            out.append(Change(f"{path}[{index}]", "removed", left=value))
    for index, value in enumerate(right):
        if index not in matched:
            out.append(Change(f"{path}[{index}]", "added", right=value))


def json_diff(left: str, right: str, *, ignore_order: bool = False) -> list[Change]:
    for text in (left, right):
        if len(text) > MAX_TEXT_BYTES:
            raise DiffError("JSON grande demais (limite de 5 MB).")
    a, b = parse_json(left, "A"), parse_json(right, "B")
    changes: list[Change] = []
    try:
        _walk("$", a, b, ignore_order, changes)
    except RecursionError as error:
        raise DiffError("JSON aninhado demais.") from error
    return changes


def short_value(value: Any, limit: int = 200) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def json_report(changes: list[Change]) -> str:
    items = []
    for change in changes:
        item: dict[str, Any] = {"caminho": change.path}
        item["tipo"] = {"added": "adicionado", "removed": "removido", "changed": "alterado"}[
            change.kind
        ]
        if change.kind != "added":
            item["antes"] = change.left
        if change.kind != "removed":
            item["depois"] = change.right
        items.append(item)
    return json.dumps(items, ensure_ascii=False, indent=2)


# -- imagens ----------------------------------------------------------------
@dataclass(frozen=True)
class ImageDiff:
    size_left: tuple[int, int]
    size_right: tuple[int, int]
    changed: int
    total: int
    box: tuple[int, int, int, int] | None
    diff_png: bytes
    preview_left: bytes
    preview_right: bytes
    preview_diff: bytes

    @property
    def percent(self) -> float:
        return 100.0 * self.changed / self.total if self.total else 0.0

    @property
    def equal(self) -> bool:
        return self.changed == 0 and self.size_left == self.size_right


def _load(path: Path, label: str):
    from PIL import Image, ImageOps

    try:
        with Image.open(path, formats=images.FORMATS) as source:
            if source.width * source.height > MAX_PIXELS:
                raise DiffError(f"Imagem {label} grande demais (limite de 40 megapixels).")
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except Image.DecompressionBombError as error:
        raise DiffError(f"Imagem {label} grande demais.") from error
    except DiffError:
        raise
    except (OSError, SyntaxError, ValueError) as error:
        raise DiffError(f"Não foi possível abrir a imagem {label}. {images.HINT}") from error
    # A cor "escondida" sob pixels totalmente transparentes não conta como diferença.
    visible = image.getchannel("A").point(lambda a: 255 if a else 0)
    clean = Image.new("RGBA", image.size, (0, 0, 0, 0))
    clean.paste(image, (0, 0), visible)
    return clean


def _png(image, max_side: int | None = None) -> bytes:
    if max_side and max(image.size) > max_side:
        image = image.copy()
        image.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def image_diff(left: Path, right: Path, *, tolerance: int = 0) -> ImageDiff:
    """Compara pixel a pixel. tolerance: diferença máxima (0-255) por canal considerada igual."""
    from PIL import Image, ImageChops

    if not 0 <= tolerance <= 254:
        raise DiffError("A tolerância deve ficar entre 0 e 254.")
    a, b = _load(Path(left), "A"), _load(Path(right), "B")
    size = (max(a.width, b.width), max(a.height, b.height))
    if size[0] * size[1] > MAX_PIXELS:
        raise DiffError("A área combinada das imagens é grande demais.")

    def expand(image):
        canvas = Image.new("RGBA", size, (0, 0, 0, 0))
        canvas.paste(image, (0, 0))
        return canvas

    wide_a, wide_b = expand(a), expand(b)
    bands = ImageChops.difference(wide_a, wide_b).split()
    strongest = bands[0]
    for band in bands[1:]:
        strongest = ImageChops.lighter(strongest, band)
    mask = strongest.point(lambda v: 255 if v > tolerance else 0)
    # Área que só existe numa das imagens sempre conta como diferente.
    common = (min(a.width, b.width), min(a.height, b.height))
    outside = Image.new("L", size, 0)
    for image in (a, b):
        outside.paste(255, (0, 0, image.width, image.height))
    outside.paste(0, (0, 0, *common))
    mask = ImageChops.lighter(mask, outside)

    background = Image.new("RGBA", size, (255, 255, 255, 255))
    faded = Image.alpha_composite(background, wide_a).convert("L").point(lambda v: 150 + v * 2 // 5)
    highlight = faded.convert("RGB")
    highlight.paste((230, 0, 110), (0, 0), mask)

    return ImageDiff(
        size_left=a.size,
        size_right=b.size,
        changed=mask.histogram()[255],
        total=size[0] * size[1],
        box=mask.getbbox(),
        diff_png=_png(highlight),
        preview_left=_png(a, PREVIEW_SIZE),
        preview_right=_png(b, PREVIEW_SIZE),
        preview_diff=_png(highlight, PREVIEW_SIZE),
    )
