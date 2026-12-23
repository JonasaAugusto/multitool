"""Leitura de JWT e conferência da assinatura.

Ler não é conferir: ``decode`` só mostra o que está escrito, e nada do que ele devolve diz que o
token é confiável. O token é segredo e não aparece em erro nem em ``repr``.
"""

from __future__ import annotations

import base64
import json
import re
import unicodedata
import warnings as python_warnings
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

ALGORITHMS = (
    *("HS256", "HS384", "HS512", "RS256", "RS384", "RS512", "PS256", "PS384", "PS512"),
    *("ES256", "ES384", "ES512", "EdDSA"),
)
MAX_TOKEN = 256 * 1024
_MAX_DEPTH = 100
_MAX_INDENT = 20  # acima disso o recuo para de crescer: um token hostil geraria um texto enorme
_PARTS = ("O cabeçalho", "O conteúdo", "A assinatura")
_PREFIX = re.compile(r"(?:authorization\s*:\s*)?bearer\s+", re.IGNORECASE)
_NOT_BASE64URL = re.compile(r"[^A-Za-z0-9_-]")
# O "+" possessivo e o fecho opcional mantêm o custo proporcional ao tamanho do texto.
_JSON_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*+"?|[\[\]{},:]|[^\s\[\]{},:"]+', re.DOTALL)
_ALGORITHM_NAME = re.compile(r"[A-Za-z0-9+-]{1,16}")
_HIDDEN = ("Cc", "Cf", "Cs", "Zl", "Zp")  # controle, direção do texto e quebras de linha exóticas

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MILLISECONDS = 10**11  # em segundos, seria depois do ano 5000; em milissegundos, é 1973
_TOO_LARGE = 10**14
_LONG_TERM = timedelta(days=3653)
_UNITS = (  # segundos, singular, plural e a partir de quantas unidades vale usar
    (365 * 86400, "ano", "anos", 2),
    (30 * 86400, "mês", "meses", 2),
    (86400, "dia", "dias", 1),
    (3600, "hora", "horas", 1),
    (60, "minuto", "minutos", 1),
    (1, "segundo", "segundos", 1),
)
_DATES = {  # campo: descrição, frase do passado e frase do futuro
    "exp": ("Expira em", "expirou", "expira"),
    "nbf": ("Vale a partir de", "começou a valer", "começa a valer"),
    "iat": ("Emitido em", "emitido", "emitido no futuro,"),
    "auth_time": ("Login feito em", "login feito", "login no futuro,"),
}
EXPIRED = "expirado"
NOT_YET = "ainda não vale"
IN_TIME = "dentro do prazo"
NO_LIMIT = "sem prazo"
UNREADABLE = "prazo ilegível"

_KEY_SOURCES = ("jku", "x5u", "jwk", "x5c")
_REPEATED = "Há chave repetida no {}: aqui vale a última, mas outro programa pode usar a primeira."

UNVERIFIED = "Assinatura não conferida: qualquer pessoa pode ter escrito este conteúdo."


class JwtError(ValueError):
    """Erro com mensagem pronta para o usuário, sem trecho do token nem da chave."""


@dataclass(frozen=True)
class DateClaim:
    name: str
    label: str
    utc: str
    local: str
    relation: str  # "expirou há 3 dias"


@dataclass(frozen=True, repr=False)
class Decoded:
    """O que está escrito no token. Nada aqui foi conferido."""

    header: dict
    payload: object  # texto, se o conteúdo não for JSON
    header_text: str
    payload_text: str
    declared_algorithm: str  # vazio, se o token não declarar um
    dates: tuple[DateClaim, ...]
    time_state: str  # EXPIRED, NOT_YET, IN_TIME, NO_LIMIT ou UNREADABLE
    warnings: tuple[str, ...]
    payload_is_json: bool = True

    def __repr__(self) -> str:
        return "Decoded(<assinatura não conferida; conteúdo oculto>)"


class Status(StrEnum):
    VALID = "valida"
    INVALID = "invalida"
    NOT_VERIFIED = "nao_verificada"


@dataclass(frozen=True)
class Verification:
    """Resultado só da assinatura; o prazo está em ``Decoded.time_state``."""

    status: Status
    message: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Json:
    value: object = field(repr=False)
    repeated: bool


@dataclass(frozen=True, repr=False)
class _Token:
    header: _Json
    header_text: str
    payload: bytes
    signature: bytes
    compact: str
    padded: bool


def _visible(text: str, keep: str = "") -> str:
    """Troca por ``\\uXXXX`` o que não se vê e poderia enganar quem lê ou mexer no terminal."""
    return "".join(
        "".join(f"\\u{unit:04x}" for unit in _utf16(char))
        if unicodedata.category(char) in _HIDDEN and char not in keep
        else char
        for char in text
    )


def _utf16(char: str) -> tuple[int, ...]:
    data = char.encode("utf-16-be", "surrogatepass")
    return tuple(int.from_bytes(data[i : i + 2]) for i in range(0, len(data), 2))


def indent_json(text: str) -> str:
    """JSON com recuo, sem mudar números nem perder chaves repetidas. ``text`` já foi conferido."""
    parts: list[str] = []
    depth = 0
    previous = ""
    for token in _JSON_TOKEN.findall(text):
        if token in ("}", "]"):
            depth -= 1
            if previous not in ("{", "["):
                parts.append("\n" + "  " * min(depth, _MAX_INDENT))
        elif previous in ("{", "[", ","):
            parts.append("\n" + "  " * min(depth, _MAX_INDENT))
        if token in ("{", "["):
            depth += 1
        if token[0] == '"':
            token = _visible(json.dumps(json.loads(token), ensure_ascii=False))
        parts.append(": " if token == ":" else token)
        previous = token
    return "".join(parts)


def _integer(text: str) -> int | float:
    try:
        return int(text)
    except ValueError:  # o Python recusa inteiros com milhares de algarismos
        return float(text)


def _refuse_constant(name: str) -> None:
    raise ValueError(name)  # NaN e Infinity não são JSON


def _too_deep(text: str) -> bool:
    depth = 0
    for token in _JSON_TOKEN.findall(text):
        depth += (token in ("{", "[")) - (token in ("}", "]"))
        if depth > _MAX_DEPTH:
            return True
    return False


def _read_json(data: bytes) -> tuple[_Json, str] | None:
    """Valor e texto do JSON, ou ``None``. O erro original não sai daqui: ele guarda o texto."""
    repeated = False

    def pairs(items: list[tuple[str, object]]) -> dict:
        nonlocal repeated
        result = dict(items)
        repeated = repeated or len(result) < len(items)
        return result

    try:
        text = data.decode("utf-8")
        if _too_deep(text):
            return None
        value = json.loads(
            text, object_pairs_hook=pairs, parse_int=_integer, parse_constant=_refuse_constant
        )
    except (ValueError, RecursionError):
        return None
    return _Json(value, repeated), text


def _decode_part(name: str, text: str) -> bytes:
    stripped = text.rstrip("=")
    padding = len(text) - len(stripped)
    if wrong := _NOT_BASE64URL.search(stripped):
        raise JwtError(
            f"{name} não está em base64url: há um caractere inesperado na posição "
            f"{wrong.start() + 1}."
        )
    data = None
    if len(stripped) % 4 != 1 and (not padding or (padding < 3 and len(text) % 4 == 0)):
        data = base64.urlsafe_b64decode(stripped + "=" * (-len(stripped) % 4))
        # Os bits que sobram no último caractere têm de ser zero; senão, há duas grafias do mesmo.
        if base64.urlsafe_b64encode(data).decode("ascii").rstrip("=") != stripped:
            data = None
    if data is None:
        raise JwtError(
            f"{name} não está em base64url: o fim, na posição {len(text)}, está cortado ou errado."
        )
    return data


def _clean(token: str) -> str:
    """Tira o que costuma vir junto na cópia: aspas, ``Bearer``, espaços e quebras de linha."""
    text = token.strip(" \t\r\n\ufeff\"'`")
    text = _PREFIX.sub("", text, count=1) if _PREFIX.match(text) else text
    return "".join(text.strip("\"'`").split())


def _split(token: str) -> _Token:
    if len(token) > MAX_TOKEN:
        raise JwtError(f"O token passa do limite de {MAX_TOKEN // 1024} KB.")
    compact = _clean(token)
    if not compact:
        raise JwtError("Nenhum token foi informado.")
    count = compact.count(".") + 1
    if count == 5:
        raise JwtError(
            "Este é um token cifrado (JWE), com 5 partes: sem a chave de quem o recebe, o conteúdo "
            "não pode ser lido aqui."
        )
    if count != 3:
        raise JwtError(f"Um JWT tem 3 partes separadas por ponto; aqui há {count}.")
    texts = compact.split(".")
    header = _read_json(_decode_part(_PARTS[0], texts[0]))
    if header is None or not isinstance(header[0].value, dict):
        raise JwtError("O cabeçalho não é um objeto JSON que se possa ler.")
    # Com b64 falso (RFC 7797) o conteúdo vai como está, sem base64url.
    raw = header[0].value.get("b64") is False
    payload = texts[1].encode("utf-8", "replace") if raw else _decode_part(_PARTS[1], texts[1])
    return _Token(
        header=header[0],
        header_text=indent_json(header[1]),
        payload=payload,
        signature=_decode_part(_PARTS[2], texts[2]),
        compact=compact,
        padded="=" in (texts[0] + texts[2] if raw else compact),
    )


def _span(seconds: int) -> str:
    for size, singular, plural, least in _UNITS:
        if (count := seconds // size) >= least:
            return f"{count} {singular if count == 1 else plural}"
    return ""


def _relation(name: str, when: datetime, now: datetime) -> str:
    _label, past, future = _DATES[name]
    seconds = (when - now).total_seconds()
    span = _span(int(abs(seconds)))
    if seconds > 0:
        return f"{future} em {span or 'menos de 1 segundo'}"
    return f"{past} há {span}" if span else f"{past} agora"


def _local(when: datetime) -> str:
    try:
        return when.astimezone().strftime("%d/%m/%Y %H:%M:%S (UTC%:z)")
    except (OSError, OverflowError, ValueError):  # o Windows só converte até o ano 3000
        return "hora local indisponível"


def _instant(value: object) -> datetime | str:
    """A data do campo ou o motivo de não dar para ler."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "não é um número"
    if value < 0:
        return "é negativo"
    if _MILLISECONDS <= value < _TOO_LARGE:
        return "parece estar em milissegundos, e o padrão pede segundos"
    if value >= _TOO_LARGE:
        return "é grande demais para ser uma data"
    return _EPOCH + timedelta(seconds=value)


def _read_dates(
    payload: object, now: datetime
) -> tuple[tuple[DateClaim, ...], str, tuple[str, ...]]:
    """Datas, situação do prazo e avisos. ``exp`` igual a agora já conta como expirado."""
    dates, warnings = [], []
    found: dict[str, datetime] = {}
    unreadable: set[str] = set()
    for name, (label, _past, _future) in _DATES.items():
        if not isinstance(payload, dict) or name not in payload:
            continue
        when = _instant(payload[name])
        if isinstance(when, str):
            unreadable.add(name)
            warnings.append(f"O campo {name} {when}; a data foi ignorada.")
            continue
        found[name] = when
        utc = when.strftime("%d/%m/%Y %H:%M:%S UTC")
        dates.append(DateClaim(name, label, utc, _local(when), _relation(name, when, now)))
    expires, starts = found.get("exp"), found.get("nbf")
    if "iat" in found and found["iat"] > now:
        warnings.append("A emissão está no futuro: o relógio de um dos lados pode estar errado.")
    if expires and starts and starts >= expires:
        warnings.append("O token expira antes de começar a valer.")
    if expires and expires - now > _LONG_TERM:
        warnings.append("O prazo passa de 10 anos.")
    if expires and expires <= now:
        state = EXPIRED
    elif starts and starts > now:
        state = NOT_YET
    elif unreadable & {"exp", "nbf"}:
        state = UNREADABLE
    else:
        state = IN_TIME if expires else NO_LIMIT
    return tuple(dates), state, tuple(warnings)


def _is_none(algorithm: str) -> bool:
    return algorithm.strip().lower() == "none"


def _header_warnings(parts: _Token, algorithm: str) -> list[str]:
    header = parts.header.value
    warnings = []
    if _is_none(algorithm):
        warnings.append(f'O token não tem assinatura: ele declara alg "{algorithm}".')
    elif not algorithm:
        warnings.append("O cabeçalho não declara um algoritmo (alg).")
    if not parts.signature and not _is_none(algorithm):
        warnings.append("A parte da assinatura está vazia.")
    if parts.header.repeated:
        warnings.append(_REPEATED.format("cabeçalho"))
    if found := [name for name in _KEY_SOURCES if name in header]:
        warnings.append(
            f"O cabeçalho indica de onde tirar a chave ({', '.join(found)}). Isso nunca é usado "
            "nem buscado: quem forja um token também escolhe essa chave."
        )
    return warnings


def decode(token: str, *, now: datetime | None = None) -> Decoded:
    """Mostra o que está escrito no token, sem conferir a assinatura."""
    parts = _split(token)
    header = parts.header.value
    declared = header.get("alg")
    algorithm = _visible(declared) if isinstance(declared, str) else ""
    warnings = [UNVERIFIED, *_header_warnings(parts, algorithm)]
    if parts.padded:
        warnings.append('O token traz "=" no fim de uma parte, o que o padrão não permite.')
    content = _read_json(parts.payload)
    if content is None:
        payload: object = parts.payload.decode("utf-8", "backslashreplace")
        payload_text = _visible(payload, keep="\n\t")
        warnings.append("O conteúdo não é um JSON que se possa ler; ele aparece como texto.")
    else:
        payload, payload_text = content[0].value, indent_json(content[1])
        if not isinstance(payload, dict):
            warnings.append("O conteúdo não é um objeto JSON, como se espera de um JWT.")
        if content[0].repeated:
            warnings.append(_REPEATED.format("conteúdo"))
    dates, time_state, date_warnings = _read_dates(
        payload, (now or datetime.now(UTC)).astimezone(UTC)
    )
    warnings += date_warnings
    return Decoded(
        header=header,
        payload=payload,
        header_text=parts.header_text,
        payload_text=payload_text,
        declared_algorithm=algorithm,
        dates=dates,
        time_state=time_state,
        warnings=tuple(warnings),
        payload_is_json=content is not None,
    )


def _refusal(parts: _Token, algorithm: str) -> str:
    """Por que nem vale a pena olhar a chave; vazio, se o token puder ser conferido."""
    header = parts.header.value
    declared = header.get("alg")
    if parts.header.repeated:
        return "o cabeçalho tem chave repetida, e cada programa leria um valor."
    if not isinstance(declared, str) or not declared:
        return "o token não declara um algoritmo."
    if _is_none(declared):
        return 'o token declara alg "none", ou seja, não tem assinatura.'
    if declared != algorithm:
        name = declared if _ALGORITHM_NAME.fullmatch(declared) else "um nome fora do padrão"
        return (
            f"o token declara {name}, e você escolheu {algorithm}. Confirme o algoritmo com quem "
            "emite o token, sem copiar o do token."
        )
    if header.get("b64", True) is not True:
        return "o conteúdo vai sem base64url (b64), o que este leitor não confere."
    if "crit" in header and header["crit"] != ["b64"]:
        return "o token exige uma extensão (crit) que este leitor não conhece."
    if not isinstance(header.get("kid", ""), str):
        return "o kid do cabeçalho não é um texto."
    if not parts.signature:
        return "a parte da assinatura está vazia."
    return ""


def _check_signature(compact: str, algorithm: str, key: object) -> bool | None:
    """Se a assinatura confere; ``None``, se a biblioteca não conseguir conferir."""
    from jwt.api_jws import PyJWS
    from jwt.exceptions import InvalidSignatureError

    try:
        with python_warnings.catch_warnings():
            python_warnings.simplefilter("ignore")  # chave curta já virou aviso em load_key
            PyJWS().decode_complete(compact, key, algorithms=[algorithm])
    except InvalidSignatureError:
        return False
    except Exception:  # o erro original pode citar o token; quem chama dá a mensagem
        return None
    return True


def verify(token: str, algorithm: str, key: str, *, secret_is_base64: bool = False) -> Verification:
    """Confere a assinatura com o algoritmo escolhido pelo usuário, nunca com o do token.

    Levanta ``JwtError`` se o token não puder ser lido ou se a chave for recusada.
    """
    from .keys import load_key

    if algorithm not in ALGORITHMS:
        raise JwtError(f"Escolha um destes algoritmos: {', '.join(ALGORITHMS)}.")
    parts = _split(token)
    reason = _refusal(parts, algorithm)
    if not reason and not key.strip():
        reason = "nenhuma chave foi informada."
    if reason:
        return Verification(Status.NOT_VERIFIED, f"Assinatura não conferida: {reason}")
    loaded, warnings = load_key(
        algorithm, key, kid=parts.header.value.get("kid"), secret_is_base64=secret_is_base64
    )
    result = _check_signature(parts.compact, algorithm, loaded)
    if result is None:
        return Verification(
            Status.NOT_VERIFIED,
            "Assinatura não conferida: não foi possível usar esta chave com este token.",
            warnings,
        )
    if not result:
        return Verification(
            Status.INVALID,
            "Assinatura inválida para esta chave: o token foi alterado ou assinado com outra "
            "chave. Não confie no conteúdo.",
            warnings,
        )
    return Verification(
        Status.VALID,
        "Assinatura válida para esta chave. Isso não confirma prazo, emissor nem permissões.",
        warnings,
    )
