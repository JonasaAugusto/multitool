"""Desenho dos QR Codes e geração em lote a partir de CSV, sem Qt."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from featherbox.tools.qr_batch import payloads
from featherbox.tools.qr_batch.payloads import PayloadError

KINDS = ("wifi", "vcard", "pix")
FORMATS = ("png", "svg")
MAX_ROWS = 1000
MAX_CSV_BYTES = 2 * 1024 * 1024
# (colunas, obrigatórias)
COLUMNS = {
    "wifi": (("ssid", "senha", "seguranca", "oculta", "arquivo"), ("ssid",)),
    "vcard": (
        (
            "nome",
            "telefone",
            "email",
            "empresa",
            "cargo",
            "site",
            "endereco",
            "nota",
            "arquivo",
        ),
        ("nome",),
    ),
    "pix": (
        ("chave", "tipo_chave", "nome", "cidade", "valor", "txid", "descricao", "arquivo"),
        ("chave", "nome", "cidade"),
    ),
}
_EXAMPLES = {
    "wifi": [
        ["Rede Exemplo", "senha-exemplo-123", "WPA", "nao", "recepcao"],
        ["Rede Visitantes", "", "nopass", "nao", "visitantes"],
    ],
    "vcard": [
        [
            "Maria Exemplo",
            "+55 11 90000-0000",
            "maria@exemplo.com",
            "Empresa Exemplo",
            "Analista",
            "https://exemplo.com",
            "",
            "",
            "maria",
        ]
    ],
    "pix": [
        [
            "123e4567-e12b-12d1-a456-426655440000",
            "aleatoria",
            "Fulano de Tal",
            "Brasilia",
            "10,50",
            "PEDIDO001",
            "",
            "pedido-001",
        ],
        ["pix@exemplo.com", "email", "Fulano de Tal", "Brasilia", "", "", "", "sem-valor"],
    ],
}
_YES = {"sim", "s", "true", "1", "x", "yes"}
_NO = {"", "nao", "n", "false", "0", "no"}


def build(kind: str, values: Mapping[str, str]) -> str:
    """Monta o conteúdo a partir de um dicionário com as colunas do CSV."""
    get = {key: (value or "") for key, value in values.items()}.get
    if kind == "wifi":
        password = get("senha", "")
        security = get("seguranca", "").strip()
        known = {"wpa": "WPA", "wpa2": "WPA", "wpa3": "WPA", "wep": "WEP", "nopass": "nopass"}
        known["aberta"] = "nopass"
        if security:
            security = known.get(security.lower(), security)
        else:
            security = "WPA" if password else "nopass"
        hidden = _normalize(get("oculta", ""))
        if hidden not in _YES | _NO:
            raise PayloadError('Coluna "oculta": use sim ou nao.')
        return payloads.wifi(get("ssid", ""), password, security, hidden in _YES)
    if kind == "vcard":
        return payloads.vcard(
            get("nome", ""),
            phone=get("telefone", ""),
            email=get("email", ""),
            company=get("empresa", ""),
            title=get("cargo", ""),
            url=get("site", ""),
            address=get("endereco", ""),
            note=get("nota", ""),
        )
    if kind == "pix":
        return payloads.pix(
            get("chave", ""),
            get("nome", ""),
            get("cidade", ""),
            amount=get("valor", ""),
            txid=get("txid", ""),
            description=get("descricao", ""),
            key_type=_normalize(get("tipo_chave", "")) or "auto",
        )
    raise PayloadError("Tipo de QR Code inválido.")


def render(payload: str, fmt: str = "png", *, error: str = "m", scale: int = 10) -> bytes:
    import segno

    if fmt not in FORMATS or error not in ("l", "m", "q", "h") or not 1 <= scale <= 50:
        raise PayloadError("Formato, correção de erro ou tamanho inválido.")
    # UTF-8 explícito para acentos: é o que os leitores de celular esperam.
    encoding = None if payload.isascii() else "utf-8"
    try:
        code = segno.make(payload, error=error, micro=False, boost_error=False, encoding=encoding)
    except segno.DataOverflowError as failure:
        raise PayloadError("Conteúdo grande demais para um único QR Code.") from failure
    buffer = io.BytesIO()
    code.save(buffer, kind=fmt, scale=scale, border=4)
    return buffer.getvalue()


# -- CSV --------------------------------------------------------------------
def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def read_csv(path: Path, kind: str) -> list[tuple[int, dict[str, str]]]:
    """Devolve (número da linha no arquivo, valores). Aceita ; , ou tabulação."""
    columns, required = COLUMNS[kind]
    try:
        if Path(path).stat().st_size > MAX_CSV_BYTES:
            raise PayloadError("CSV grande demais (limite de 2 MB).")
        data = Path(path).read_bytes()
    except OSError as error:
        raise PayloadError(f"Não foi possível ler o CSV: {error.strerror or error}") from error
    if b"\x00" in data:
        raise PayloadError("O arquivo não é um CSV de texto (salve como CSV UTF-8).")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    header = text.split("\n", 1)[0]
    delimiter = max(";,\t", key=header.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        names = [_normalize(name).replace(" ", "_") for name in next(reader, [])]
        missing = [name for name in required if name not in names]
        if missing:
            raise PayloadError(
                f"Faltam colunas no CSV: {', '.join(missing)}. Esperadas: {', '.join(columns)}."
            )
        rows = []
        for cells in reader:
            if not any(cell.strip() for cell in cells):
                continue
            values = {n: c for n, c in zip(names, cells, strict=False) if n in columns}
            rows.append((reader.line_num, values))
            if len(rows) > MAX_ROWS:
                raise PayloadError(f"Limite de {MAX_ROWS} linhas por lote.")
    except csv.Error as error:
        raise PayloadError(f"CSV inválido: {error}.") from error
    if not rows:
        raise PayloadError("O CSV não tem linhas de dados.")
    return rows


def _safe_cell(text: str) -> str:
    """Impede que planilhas interpretem o texto como fórmula."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def _csv_bytes(rows: list[list[str]]) -> bytes:
    buffer = io.StringIO(newline="")
    csv.writer(buffer, delimiter=";").writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


def template(kind: str) -> bytes:
    """CSV de exemplo (dados fictícios) com as colunas aceitas."""
    # As células de exemplo são fixas; o "+" do telefone fica como o usuário deve digitar.
    return _csv_bytes([list(COLUMNS[kind][0]), *_EXAMPLES[kind]])


@dataclass(frozen=True)
class BatchResult:
    data: bytes  # ZIP com os códigos e o relatorio.csv
    count: int
    errors: list[str]


def _label(kind: str, values: Mapping[str, str]) -> str:
    fallback = {"wifi": "ssid", "vcard": "nome", "pix": "txid"}[kind]
    text = values.get("arquivo", "").strip() or values.get(fallback, "").strip()
    text = re.sub(r"[^\w .()-]", "_", text)[:60].strip(" .")
    return text or kind


def batch(
    kind: str,
    rows: list[tuple[int, dict[str, str]]],
    fmt: str = "png",
    *,
    error: str = "m",
    scale: int = 10,
) -> BatchResult:
    if fmt not in FORMATS:
        raise PayloadError("Formato inválido.")
    header = ["linha", "arquivo", "situacao"] + (["pix_copia_e_cola"] if kind == "pix" else [])
    report = [header]
    errors: list[str] = []
    width = max(3, len(str(len(rows))))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for index, (line, values) in enumerate(rows, 1):
            try:
                payload = build(kind, values)
                data = render(payload, fmt, error=error, scale=scale)
            except PayloadError as failure:
                errors.append(f"linha {line}: {failure}")
                report.append([str(line), "", _safe_cell(str(failure))])
                continue
            # O número na frente garante nomes únicos.
            name = f"{index:0{width}d}-{_label(kind, values)}.{fmt}"
            archive.writestr(name, data)
            extra = [payload] if kind == "pix" else []
            report.append([str(line), _safe_cell(name), "ok", *extra])
        archive.writestr("relatorio.csv", _csv_bytes(report))
    return BatchResult(buffer.getvalue(), len(rows) - len(errors), errors)
