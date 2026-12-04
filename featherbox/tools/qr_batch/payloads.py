"""Conteúdo dos QR Codes de Wi-Fi, vCard e PIX (BR Code), sem Qt."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

SECURITY = ("WPA", "WEP", "nopass")
PIX_KEY_TYPES = ("auto", "cpf", "cnpj", "telefone", "email", "aleatoria")
_PIX_GUI = "br.gov.bcb.pix"
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_CPF_FORMATTED = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
_CNPJ = re.compile(r"[0-9A-Z]{12}\d{2}")
_TXID = re.compile(r"[A-Za-z0-9]{1,25}")


class PayloadError(ValueError):
    pass


def _line(text: str) -> str:
    return " ".join(str(text).split())


# -- Wi-Fi ------------------------------------------------------------------
def _wifi_escape(text: str) -> str:
    return re.sub(r'([\\;,:"])', r"\\\1", text)


def wifi(ssid: str, password: str = "", security: str = "WPA", hidden: bool = False) -> str:
    if not ssid.strip():
        raise PayloadError("Informe o nome da rede (SSID).")
    if len(ssid.encode("utf-8")) > 32:
        raise PayloadError("O nome da rede tem no máximo 32 bytes.")
    if security not in SECURITY:
        raise PayloadError("Segurança inválida: use WPA, WEP ou nopass.")
    if any(c in ssid + password for c in "\r\n\x00"):
        raise PayloadError("Nome e senha não podem ter quebras de linha.")
    if security == "WPA":
        is_hex_key = len(password) == 64 and all(c in "0123456789abcdefABCDEF" for c in password)
        if not (8 <= len(password) <= 63 or is_hex_key):
            raise PayloadError("A senha WPA precisa ter de 8 a 63 caracteres.")
    elif security == "WEP" and not password:
        raise PayloadError("Informe a senha da rede WEP.")
    elif security == "nopass" and password:
        raise PayloadError("Rede aberta não tem senha: apague-a ou escolha WPA.")
    parts = [f"T:{security}", f"S:{_wifi_escape(ssid)}"]
    if password:
        parts.append(f"P:{_wifi_escape(password)}")
    if hidden:
        parts.append("H:true")
    return "WIFI:" + ";".join(parts) + ";;"


# -- vCard ------------------------------------------------------------------
def _vcard_escape(text: str) -> str:
    text = text.strip().replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")


def vcard(
    name: str,
    *,
    phone: str = "",
    email: str = "",
    company: str = "",
    title: str = "",
    url: str = "",
    address: str = "",
    note: str = "",
) -> str:
    name = _line(name)
    if not name:
        raise PayloadError("Informe o nome do contato.")
    email, phone, url = email.strip(), _line(phone), url.strip()
    if email and not _EMAIL.fullmatch(email):
        raise PayloadError("E-mail inválido.")
    if phone and not re.fullmatch(r"\+?[\d\s().-]{3,30}", phone):
        raise PayloadError("Telefone inválido.")
    if url and any(c.isspace() for c in url):
        raise PayloadError("O site não pode ter espaços.")
    first, _, last = name.rpartition(" ")
    if not first:
        first, last = last, ""
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"N:{_vcard_escape(last)};{_vcard_escape(first)};;;",
        f"FN:{_vcard_escape(name)}",
    ]
    for prefix, value in (("ORG:", company), ("TITLE:", title)):
        if value.strip():
            lines.append(prefix + _vcard_escape(value))
    if phone:
        lines.append(f"TEL;TYPE=CELL:{phone}")
    if email:
        lines.append(f"EMAIL;TYPE=INTERNET:{email}")
    if url:
        lines.append(f"URL:{url}")
    if address.strip():
        lines.append(f"ADR:;;{_vcard_escape(address)};;;;")
    if note.strip():
        lines.append(f"NOTE:{_vcard_escape(note)}")
    lines.append("END:VCARD")
    return "\r\n".join(lines) + "\r\n"


# -- PIX --------------------------------------------------------------------
def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (polinômio 0x1021, valor inicial 0xFFFF), exigido pelo BR Code."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def _check_digits(base: str, weights: list[int]) -> str:
    # Valor de cada caractere = código ASCII - 48 (vale para o CNPJ alfanumérico).
    total = sum((ord(c) - 48) * w for c, w in zip(base, weights, strict=True))
    rest = total % 11
    return "0" if rest < 2 else str(11 - rest)


def valid_cpf(digits: str) -> bool:
    if not re.fullmatch(r"\d{11}", digits) or len(set(digits)) == 1:
        return False
    first = _check_digits(digits[:9], list(range(10, 1, -1)))
    second = _check_digits(digits[:9] + first, list(range(11, 1, -1)))
    return digits[9:] == first + second


def valid_cnpj(code: str) -> bool:
    if not _CNPJ.fullmatch(code) or len(set(code)) == 1:
        return False
    weights = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    first = _check_digits(code[:12], weights[1:])
    second = _check_digits(code[:12] + first, weights)
    return code[12:] == first + second


def _detect(key: str) -> str:
    if "@" in key:
        return "email"
    if _UUID.fullmatch(key.lower()):
        return "aleatoria"
    if key.startswith("+"):
        return "telefone"
    if _CPF_FORMATTED.fullmatch(key):
        return "cpf"
    bare = re.sub(r"[./\s-]", "", key).upper()
    if _CNPJ.fullmatch(bare):
        return "cnpj"
    if re.fullmatch(r"\d{11}", key):
        mobile = key[2] == "9"
        if valid_cpf(key) and not mobile:
            return "cpf"
        raise PayloadError(
            "11 dígitos podem ser CPF ou telefone: escolha o tipo da chave "
            "(ou escreva o telefone com +55)."
        )
    raise PayloadError("Não reconheci a chave PIX: escolha o tipo dela.")


def pix_key(key: str, kind: str = "auto") -> str:
    """Normaliza a chave para o formato registrado no Banco Central."""
    key = key.strip()
    if not key:
        raise PayloadError("Informe a chave PIX.")
    if kind not in PIX_KEY_TYPES:
        raise PayloadError(f"Tipo de chave inválido. Use: {', '.join(PIX_KEY_TYPES[1:])}.")
    if kind == "auto":
        kind = _detect(key)
    if kind == "email":
        result = key.lower()
        if not _EMAIL.fullmatch(result) or len(result) > 77 or not result.isascii():
            raise PayloadError("Chave de e-mail inválida (até 77 caracteres, sem acentos).")
        return result
    if kind == "aleatoria":
        result = key.lower()
        if not _UUID.fullmatch(result):
            raise PayloadError("Chave aleatória inválida (formato 8-4-4-4-12).")
        return result
    if kind == "telefone":
        if not re.fullmatch(r"\+?[\d\s().-]+", key):
            raise PayloadError("Telefone inválido.")
        digits = re.sub(r"\D", "", key)
        # Sem "+": aceita DDD + número, ou já com 55 (planilhas costumam remover o "+").
        if not key.startswith("+") and not (digits.startswith("55") and len(digits) >= 12):
            digits = "55" + digits
        if not re.fullmatch(r"55\d{10,11}|(?!55)[1-9]\d{7,14}", digits):
            raise PayloadError("Telefone inválido: use DDD + número, ex.: +55 11 91234-5678.")
        return "+" + digits
    if kind == "cpf":
        digits = re.sub(r"[.\s-]", "", key)
        if not valid_cpf(digits):
            raise PayloadError("CPF inválido (confira os dígitos e os zeros à esquerda).")
        return digits
    code = re.sub(r"[./\s-]", "", key).upper()
    if not valid_cnpj(code):
        raise PayloadError("CNPJ inválido (confira os dígitos).")
    return code


def pix_amount(text: str) -> str:
    """ "1.234,5" -> "1234.50". Vazio = o pagador digita o valor."""
    text = text.strip().removeprefix("R$").strip()
    if not text:
        return ""
    if "," in text:
        if not re.fullmatch(r"(\d{1,3}(\.\d{3})+|\d+),\d{1,2}", text):
            raise PayloadError(f'Valor inválido: "{text}".')
        text = text.replace(".", "").replace(",", ".")
    elif not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        # "1.234" seria ambíguo (mil ou um?): exige a vírgula dos centavos.
        raise PayloadError(f'Valor inválido ou ambíguo: "{text}". Use o formato 1234,50.')
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise PayloadError(f'Valor inválido: "{text}".') from error
    if value <= 0:
        raise PayloadError("O valor precisa ser maior que zero.")
    result = f"{value:.2f}"
    if len(result) > 13:
        raise PayloadError("Valor grande demais para o PIX.")
    return result


def plain(text: str) -> str:
    """Sem acentos nem caracteres fora do ASCII: o que os bancos aceitam no BR Code."""
    decomposed = unicodedata.normalize("NFKD", text)
    kept = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _line("".join(c if " " <= c <= "~" else " " for c in kept))


def _field(code: str, value: str) -> str:
    return f"{code}{len(value):02d}{value}"


def pix(
    key: str,
    name: str,
    city: str,
    *,
    amount: str = "",
    txid: str = "",
    description: str = "",
    key_type: str = "auto",
) -> str:
    """BR Code estático ("PIX copia e cola"). Nome e cidade são cortados em 25 e 15 letras."""
    key = pix_key(key, key_type)
    name, city = plain(name)[:25].strip(), plain(city)[:15].strip()
    if not name:
        raise PayloadError("Informe o nome do recebedor.")
    if not city:
        raise PayloadError("Informe a cidade do recebedor.")
    txid = txid.strip() or "***"
    if txid != "***" and not _TXID.fullmatch(txid):
        raise PayloadError("Identificador (txid): até 25 letras e números, sem espaços.")
    account = _field("00", _PIX_GUI) + _field("01", key)
    description = plain(description)
    if description:
        room = 99 - len(account) - 4
        if len(description) > room:
            if room < 1:
                raise PayloadError("Com essa chave não sobra espaço para a descrição.")
            raise PayloadError(f"Descrição longa demais: com essa chave cabem {room} caracteres.")
        account += _field("02", description)
    if len(account) > 99:
        raise PayloadError("Chave PIX longa demais.")
    value = pix_amount(amount)
    body = (
        _field("00", "01")
        + _field("26", account)
        + _field("52", "0000")
        + _field("53", "986")
        + (_field("54", value) if value else "")
        + _field("58", "BR")
        + _field("59", name)
        + _field("60", city)
        + _field("62", _field("05", txid))
        + "6304"
    )
    return f"{body}{crc16(body.encode('ascii')):04X}"
