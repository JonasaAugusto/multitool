"""Leitura de metadados de imagens, PDFs e áudios, sem Qt. Nada é alterado nos arquivos."""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from featherbox.core import images

MAX_VALUE = 500
MAX_PDF_BYTES = 300 * 1024 * 1024
IMAGE_TYPES = ("jpg", "jpeg", "png", "webp", "tif", "tiff", "gif", "bmp")
AUDIO_TYPES = (
    "mp3",
    "m4a",
    "m4b",
    "mp4",
    "ogg",
    "oga",
    "opus",
    "flac",
    "wav",
    "wma",
    "aif",
    "aiff",
)
SUPPORTED_TYPES = (*IMAGE_TYPES, "pdf", *AUDIO_TYPES)
_EXIF_IFD, _GPS_IFD = 0x8769, 0x8825
# Blocos binários sem leitura útil.
_SKIPPED_TAGS = {"MakerNote", "ExifOffset", "GPSInfo", "PrintImageMatching"}


class MetadataError(ValueError):
    pass


class PasswordError(MetadataError):
    pass


@dataclass
class Section:
    title: str
    items: list[tuple[str, str]] = field(default_factory=list)

    def add(self, name: str, value: Any) -> None:
        text = format_value(value)
        if text:
            self.items.append((name, text))


@dataclass
class Report:
    name: str
    kind: str  # imagem | pdf | audio
    sections: list[Section] = field(default_factory=list)
    gps: tuple[float, float] | None = None
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"arquivo": self.name, "tipo": self.kind}
        for section in self.sections:
            values: dict[str, Any] = {}
            for name, value in section.items:
                key, counter = name, 2
                while key in values:
                    key, counter = f"{name} ({counter})", counter + 1
                values[key] = value
            result[section.title] = values
        if self.warnings:
            result["avisos"] = self.warnings
        return result


def format_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        stripped = value.rstrip(b"\x00")
        try:
            text = stripped.decode("ascii")
        except UnicodeDecodeError:
            return f"<{len(value)} bytes binários>"
        if not text.isprintable():
            return f"<{len(value)} bytes binários>"
    elif isinstance(value, list | tuple):
        text = ", ".join(filter(None, (format_value(v) for v in value)))
    else:
        text = str(value)
    # Caracteres inválidos (surrogates soltos) quebrariam a exportação.
    text = text.encode("utf-8", "replace").decode("utf-8").replace("\x00", "").strip()
    return text if len(text) <= MAX_VALUE else text[: MAX_VALUE - 1] + "…"


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def extract(path: Path, password: str = "") -> Report:
    path = Path(path)
    try:
        info = path.stat()
        with path.open("rb") as stream:
            head = stream.read(1024)
    except OSError as error:
        raise MetadataError(f"Não foi possível ler o arquivo: {error.strerror or error}") from error
    if not path.is_file() or info.st_size == 0:
        raise MetadataError("O arquivo está vazio.")
    suffix = path.suffix.lower().lstrip(".")
    if suffix == "pdf" or head.startswith(b"%PDF-"):
        report = _pdf(path, info.st_size, password)
    elif suffix in AUDIO_TYPES:
        report = _audio(path)
    elif suffix in IMAGE_TYPES:
        report = _image(path)
    else:
        raise MetadataError("Tipo de arquivo não suportado (use foto, PDF ou áudio).")
    general = Section("Arquivo")
    general.add("Nome", path.name)
    general.add("Tamanho", f"{human_size(info.st_size)} ({info.st_size} bytes)")
    general.add("Modificado em", time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(info.st_mtime)))
    report.sections.insert(0, general)
    return report


# -- imagem -----------------------------------------------------------------
def decode_exif(name: str, value: Any) -> Any:
    """Corrige codificações comuns que o Pillow devolve cruas."""
    if name.startswith("XP") and isinstance(value, bytes | tuple):
        return bytes(value).decode("utf-16-le", "replace").rstrip("\x00")
    if name == "UserComment" and isinstance(value, bytes):
        prefix, body = value[:8], value[8:]
        if prefix == b"ASCII\x00\x00\x00":
            return body.decode("utf-8", "replace")
        if prefix == b"UNICODE\x00":
            order = "utf-16" if body[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-be"
            return body.decode(order, "replace")
        return value
    if isinstance(value, str):
        try:  # texto UTF-8 gravado num campo ASCII é lido como Latin-1
            return value.encode("latin-1").decode("utf-8")
        except UnicodeError:
            return value
    return value


def _degrees(values: Any, reference: Any, negative: str) -> float | None:
    try:
        degrees, minutes, seconds = (float(v) for v in values)
        result = degrees + minutes / 60 + seconds / 3600
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if result != result:  # NaN: frações 0/0 aparecem em arquivos reais
        return None
    ref = format_value(reference).upper()
    return -result if ref.startswith(negative) else result


def _image(path: Path) -> Report:
    from PIL import ExifTags, Image

    report = Report(path.name, "imagem")
    try:
        with Image.open(path, formats=images.FORMATS) as image:
            basic = Section("Imagem")
            basic.add("Formato", image.format)
            basic.add("Dimensões", f"{image.width} x {image.height} px")
            basic.add("Modo de cor", image.mode)
            if "dpi" in image.info:
                basic.add("DPI", " x ".join(f"{float(v):.0f}" for v in image.info["dpi"]))
            frames = getattr(image, "n_frames", 1)
            if frames > 1:
                basic.add("Quadros/páginas", frames)
            if image.info.get("icc_profile"):
                basic.add("Perfil de cor ICC", "presente")
            if image.info.get("xmp") or image.info.get("XML:com.adobe.xmp"):
                basic.add("Bloco XMP", "presente (conteúdo não detalhado)")
            report.sections.append(basic)

            if image.format == "PNG":
                text = Section("Textos do PNG")
                for key, value in image.info.items():
                    if isinstance(value, str) and key != "XML:com.adobe.xmp":
                        text.add(key, value)
                if text.items:
                    report.sections.append(text)

            exif = image.getexif()
            tags = Section("EXIF")
            for source in (dict(exif), exif.get_ifd(_EXIF_IFD)):
                for tag, value in source.items():
                    name = ExifTags.TAGS.get(tag, f"0x{tag:04x}")
                    if name not in _SKIPPED_TAGS:
                        tags.add(name, decode_exif(name, value))
            if tags.items:
                report.sections.append(tags)

            gps = exif.get_ifd(_GPS_IFD)
            if gps:
                section = Section("GPS")
                latitude = _degrees(gps.get(2), gps.get(1), "S")
                longitude = _degrees(gps.get(4), gps.get(3), "W")
                if latitude is not None and longitude is not None:
                    report.gps = (latitude, longitude)
                    section.add("Coordenadas", f"{latitude:.6f}, {longitude:.6f}")
                for tag, value in gps.items():
                    section.add(ExifTags.GPSTAGS.get(tag, f"0x{tag:04x}"), value)
                report.sections.append(section)
                report.warnings.append("Esta foto contém dados de localização (GPS).")
            if not tags.items and not gps:
                report.warnings.append("A imagem não tem dados EXIF.")
    except Image.DecompressionBombError as error:
        raise MetadataError("Imagem grande demais.") from error
    except Exception as error:  # arquivos corrompidos geram exceções variadas no Pillow
        raise MetadataError(f"Não foi possível ler a imagem. {images.HINT}") from error
    return report


# -- PDF --------------------------------------------------------------------
_PDF_KEYS = {
    "/Title": "Título",
    "/Author": "Autor",
    "/Subject": "Assunto",
    "/Keywords": "Palavras-chave",
    "/Creator": "Criado com",
    "/Producer": "Gerado por",
    "/CreationDate": "Criado em",
    "/ModDate": "Alterado em",
}


def pdf_date(text: str) -> str:
    """D:20240131120000-03'00' -> 31/01/2024 12:00:00 -03:00"""
    raw = text[2:] if text.startswith("D:") else text
    if len(raw) < 8 or not raw[:8].isdigit():
        return text
    result = f"{raw[6:8]}/{raw[4:6]}/{raw[:4]}"
    rest = raw[8:]
    if len(rest) >= 6 and rest[:6].isdigit():
        result += f" {rest[:2]}:{rest[2:4]}:{rest[4:6]}"
        zone = rest[6:].replace("'", "")
        if zone.startswith("Z"):
            result += " UTC"
        elif len(zone) >= 3 and zone[0] in "+-":
            result += f" {zone[:3]}:{zone[3:5] or '00'}"
    return result


def _pdf(path: Path, size: int, password: str) -> Report:
    from pypdf import PasswordType, PdfReader

    if size > MAX_PDF_BYTES:
        raise MetadataError("PDF grande demais (limite de 300 MB).")
    report = Report(path.name, "pdf")
    try:
        reader = PdfReader(path, strict=False)
        encrypted = reader.is_encrypted
        if encrypted and reader.decrypt(password) == PasswordType.NOT_DECRYPTED:
            raise PasswordError(
                "Senha incorreta." if password else "PDF protegido: informe a senha."
            )
        document = Section("Documento")
        document.add("Versão", reader.pdf_header.replace("%PDF-", ""))
        document.add("Páginas", len(reader.pages))
        if reader.pages:
            box = reader.pages[0].mediabox
            width, height = float(box.width), float(box.height)
            document.add(
                "Primeira página",
                f"{width:.0f} x {height:.0f} pt "
                f"({width * 25.4 / 72:.0f} x {height * 25.4 / 72:.0f} mm)",
            )
        document.add("Protegido por senha/criptografia", "sim" if encrypted else "não")
        report.sections.append(document)

        info = Section("Metadados")
        for key, value in (reader.metadata or {}).items():
            value = getattr(value, "get_object", lambda v=value: v)()
            text = format_value(value)
            if key in ("/CreationDate", "/ModDate"):
                text = pdf_date(text)
            info.add(_PDF_KEYS.get(key, str(key).lstrip("/")), text)
        if info.items:
            report.sections.append(info)

        _xmp(reader, report)
        if not info.items and len(report.sections) == 1:
            report.warnings.append("O PDF não tem metadados.")
    except MetadataError:
        raise
    except Exception as error:  # PDFs malformados geram exceções variadas no pypdf
        raise MetadataError("Não foi possível ler o PDF (corrompido ou inválido).") from error
    return report


def _xmp(reader: Any, report: Report) -> None:
    try:
        xmp = reader.xmp_metadata
        if xmp is None:
            return
        section = Section("XMP")
        for label, name in (
            ("Título", "dc_title"),
            ("Autores", "dc_creator"),
            ("Descrição", "dc_description"),
            ("Criado com", "xmp_creator_tool"),
            ("Gerado por", "pdf_producer"),
            ("Criado em", "xmp_create_date"),
            ("Alterado em", "xmp_modify_date"),
        ):
            value = getattr(xmp, name, None)
            if isinstance(value, dict):
                value = list(value.values())
            section.add(label, value)
        if section.items:
            report.sections.append(section)
    except Exception:  # XMP é opcional; um bloco inválido não invalida o resto
        report.warnings.append("O bloco XMP do PDF é inválido e foi ignorado.")


# -- áudio ------------------------------------------------------------------
_TAG_NAMES = {
    "title": "Título",
    "artist": "Artista",
    "album": "Álbum",
    "albumartist": "Artista do álbum",
    "composer": "Compositor",
    "genre": "Gênero",
    "year": "Ano",
    "track": "Faixa",
    "track_total": "Total de faixas",
    "disc": "Disco",
    "disc_total": "Total de discos",
    "comment": "Comentário",
}


def _audio(path: Path) -> Report:
    from tinytag import TinyTag

    report = Report(path.name, "audio")
    try:
        tag = TinyTag.get(path)
    except Exception as error:  # ParseError e erros de leitura em arquivos truncados
        raise MetadataError("Não foi possível ler o áudio (corrompido ou inválido).") from error
    audio = Section("Áudio")
    if tag.duration is not None:
        minutes, seconds = divmod(tag.duration, 60)
        audio.add("Duração", f"{int(minutes)}:{seconds:05.2f}")
    if tag.bitrate:
        audio.add("Taxa de bits", f"{tag.bitrate:.0f} kbps")
    if tag.samplerate:
        audio.add("Amostragem", f"{tag.samplerate} Hz")
    audio.add("Canais", tag.channels)
    if tag.bitdepth:
        audio.add("Profundidade", f"{tag.bitdepth} bits")
    if not audio.items:
        raise MetadataError("Não foi possível reconhecer o conteúdo como áudio.")
    report.sections.append(audio)

    tags = Section("Tags")
    for key, label in _TAG_NAMES.items():
        tags.add(label, getattr(tag, key, None))
    for key, values in tag.other.items():
        tags.add(key, values)
    if tags.items:
        report.sections.append(tags)
    else:
        report.warnings.append("O áudio não tem tags.")
    return report


def export_json(reports: Iterable[Report]) -> bytes:
    return json.dumps([r.as_dict() for r in reports], ensure_ascii=False, indent=2).encode("utf-8")


def as_text(reports: Iterable[Report]) -> str:
    lines: list[str] = []
    for report in reports:
        lines.append(f"== {report.name}")
        for section in report.sections:
            lines.append(f"[{section.title}]")
            lines.extend(f"{name}: {value}" for name, value in section.items)
        lines.extend(f"Aviso: {warning}" for warning in report.warnings)
        lines.append("")
    return "\n".join(lines)
