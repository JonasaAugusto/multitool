"""Situação de endereços pela linha de comando: ``python -m painel_status.cli ok.exemplo.com``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import httpx

from featherbox_kit import cli

from . import logic


def _line(endpoint: logic.Endpoint, result: logic.CheckResult, as_json: bool) -> str:
    if as_json:
        record = {
            "rotulo": endpoint.label,
            "endereco": endpoint.url,
            "no_ar": result.ok,
            "status": result.status,
            "latencia_ms": result.latency_ms,
            "detalhe": result.detail,
            "horario": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(result.at)),
        }
        return json.dumps(record, ensure_ascii=False) + "\n"
    state = "no ar" if result.ok else "FALHA"
    name = f"{endpoint.label} — {endpoint.url}" if endpoint.label else endpoint.url
    latency = "" if result.latency_ms is None else f"  {result.latency_ms} ms"
    return f"{state}  {name}  {result.detail}{latency}\n"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Envia um GET a cada endereço e mostra o que está no ar.",
        epilog="Código de saída: 0 se tudo está no ar; 1 se algum endereço falhou. Endereços "
        "locais são aceitos.",
    )
    parser.add_argument(
        "endereco",
        nargs="*",
        help='endereço http(s) ou "rótulo | endereço"; sem esquema, usa https',
    )
    parser.add_argument(
        "--arquivo", help='lista em UTF-8, uma linha por endereço; "-" lê da entrada padrão'
    )
    parser.add_argument("--json", action="store_true", help="um objeto JSON por linha")
    cli.add_output(parser)
    return parser


def main(argv: list[str] | None = None, transport: httpx.AsyncBaseTransport | None = None) -> int:
    """``transport`` troca a rede nos testes."""
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    if bool(args.endereco) == bool(args.arquivo):
        parser.error("informe endereços ou --arquivo, um dos dois")

    def action() -> int:
        cli.check_output(args)
        text = cli.read_text(args.arquivo) if args.arquivo else "\n".join(args.endereco)
        endpoints = logic.parse_endpoints(text, limit=None)
        found = asyncio.run(logic.check_all((e.url for e in endpoints), transport=transport))
        cli.write_output(args, "".join(_line(e, found[e.url], args.json) for e in endpoints))
        print(logic.summarize(list(found.values()))[1], file=sys.stderr)
        return 0 if all(result.ok for result in found.values()) else 1

    return cli.run(action, logic.ProjectError)


if __name__ == "__main__":
    raise SystemExit(main())
