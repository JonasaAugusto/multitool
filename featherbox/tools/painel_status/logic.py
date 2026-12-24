"""Projetos, verificação HTTP e resumo de situação. Sem Qt."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from featherbox_kit import net

TIMEOUT_SECONDS = 60.0  # serviços "dormindo" podem demorar a responder
MAX_NAME = 80
MAX_LABEL = 40
MAX_ENDPOINTS = 20
MAX_URL = 2000
_CONCURRENCY = 8


class ProjectError(ValueError):
    pass


@dataclass(frozen=True)
class Endpoint:
    url: str
    label: str = ""


@dataclass(frozen=True)
class Project:
    name: str
    endpoints: tuple[Endpoint, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "endpoints": [{"url": e.url, "label": e.label} for e in self.endpoints],
        }


def normalize_url(text: str) -> str:
    text = text.strip()
    if not text or any(c.isspace() or not c.isprintable() for c in text):
        raise ProjectError("Informe um endereço sem espaços.")
    if len(text) > MAX_URL:
        raise ProjectError("Endereço longo demais.")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        _ = parts.port
        httpx.URL(text)
    except (ValueError, httpx.InvalidURL) as error:
        raise ProjectError(f"Endereço inválido: {text}") from error
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ProjectError("Use um endereço http:// ou https:// válido.")
    if parts.username or parts.password:
        raise ProjectError("Não inclua usuário ou senha no endereço.")
    return urlunsplit(parts)


def parse_endpoints(text: str, limit: int | None = MAX_ENDPOINTS) -> tuple[Endpoint, ...]:
    """Uma linha por serviço: "endereço" ou "rótulo | endereço". ``limit=None`` aceita todos."""
    endpoints: list[Endpoint] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        label, separator, address = line.partition("|")
        if not separator:
            label, address = "", line
        elif "://" in label:  # o "|" faz parte do próprio endereço
            label, address = "", line
        url = normalize_url(address)
        if any(e.url == url for e in endpoints):
            raise ProjectError(f"Endereço repetido: {url}")
        endpoints.append(Endpoint(url, label.strip()[:MAX_LABEL]))
    if not endpoints:
        raise ProjectError("Informe pelo menos um endereço.")
    if limit is not None and len(endpoints) > limit:
        raise ProjectError(f"No máximo {limit} endereços por projeto.")
    return tuple(endpoints)


def format_endpoints(project: Project) -> str:
    return "\n".join(f"{e.label} | {e.url}" if e.label else e.url for e in project.endpoints)


def make_project(name: str, endpoints: str) -> Project:
    name = name.strip()
    if not name:
        raise ProjectError("Dê um nome ao projeto.")
    if len(name) > MAX_NAME:
        raise ProjectError(f"O nome passa de {MAX_NAME} caracteres.")
    return Project(name, parse_endpoints(endpoints))


def project_from_dict(value: Any) -> Project | None:
    """Lê um registro salvo (ou vindo de backup), revalidando os endereços."""
    if not isinstance(value, dict) or not isinstance(value.get("name"), str):
        return None
    stored = value.get("endpoints")
    endpoints = []
    for entry in stored if isinstance(stored, list) else []:
        try:
            label = entry.get("label", "")
            endpoints.append(
                Endpoint(normalize_url(entry["url"]), label if isinstance(label, str) else "")
            )
        except (AttributeError, KeyError, TypeError, ProjectError):
            continue
    return Project(value["name"], tuple(endpoints[:MAX_ENDPOINTS]))


# -- verificação --------------------------------------------------------------
@dataclass(frozen=True)
class CheckResult:
    ok: bool
    status: int | None
    latency_ms: int | None
    detail: str
    at: float


async def check(url: str, client: httpx.AsyncClient, timeout: float = TIMEOUT_SECONDS):
    """Um GET; só o cabeçalho interessa. Nunca levanta erro de rede."""
    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout):
            status = await net.status(client, url)
    except (TimeoutError, httpx.TimeoutException):
        return CheckResult(False, None, None, "Tempo esgotado", time.time())
    except net.NetError as error:  # redirecionamento que não pode ser seguido
        return CheckResult(False, None, None, str(error), time.time())
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
        return CheckResult(False, None, None, "Sem resposta", time.time())
    latency = int((time.perf_counter() - started) * 1000)
    return CheckResult(status < 400, status, latency, f"HTTP {status}", time.time())


async def check_all(
    urls: Iterable[str],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> dict[str, CheckResult]:
    unique = list(dict.fromkeys(urls))
    gate = asyncio.Semaphore(_CONCURRENCY)
    async with httpx.AsyncClient(
        timeout=timeout,
        transport=transport,
        headers={"User-Agent": "Featherbox-Status"},
    ) as client:

        async def one(url: str) -> CheckResult:
            async with gate:
                return await check(url, client, timeout)

        results = await asyncio.gather(*(one(url) for url in unique))
    return dict(zip(unique, results, strict=True))


def summarize(results: Sequence[CheckResult | None]) -> tuple[str, str]:
    """(nível do StatusLabel, texto) para um conjunto de serviços."""
    if not results:
        return "warn", "Sem endereços válidos"
    checked = [r for r in results if r is not None]
    if not checked:
        return "", "○ Ainda não verificado"
    failing = sum(not r.ok for r in checked)
    unknown = len(results) - len(checked)
    suffix = f" ({unknown} ainda sem verificação)" if unknown else ""
    if failing == len(results):
        return "error", "● Fora do ar"
    if failing:
        return "warn", f"● Parcial: {failing} de {len(results)} sem resposta{suffix}"
    if unknown:
        return "", f"○ Verificação incompleta{suffix}"
    return "ok", "● No ar"
