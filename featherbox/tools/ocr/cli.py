"""Texto de imagens pela linha de comando: ``python -m ocr.cli foto.png --saida texto.txt``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.ai import AIClient, AIError
from featherbox_kit.cli_ai import (
    add_ai,
    add_confirmation,
    add_preview,
    client_or_env,
    confirm_sending,
    deepseek_client,
    show_sending,
    show_usage,
)

from . import improve, logic, risk

__all__ = ["deepseek_client", "main"]  # a tela avulsa (ui.py) usa o mesmo cliente


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Lê o texto de fotos, prints e digitalizações, sem usar a internet. "
        "Só --corrigir e --estruturar usam IA."
    )
    parser.add_argument(
        "imagens", nargs="+", type=Path, help=f"arquivos: {', '.join(logic.EXTENSIONS)}"
    )
    parser.add_argument(
        "--formato",
        choices=(*logic.FORMATS, "csv"),
        help="padrão: o da extensão de --saida, ou txt; com --estruturar, json (padrão) ou csv",
    )
    parser.add_argument(
        "--disposicao",
        choices=logic.LAYOUTS,
        default="linhas",
        help="no txt: manter as linhas da imagem ou unir em parágrafos (padrão: linhas)",
    )
    parser.add_argument(
        "--sem-girar",
        action="store_true",
        help="não corrige imagens deitadas ou de cabeça para baixo",
    )
    group = parser.add_argument_group("IA, só a pedido")
    action = group.add_mutually_exclusive_group()
    action.add_argument(
        "--corrigir",
        action="store_true",
        help="corrige erros de leitura; o que mudaria número, nome ou sentido fica como estava "
        "e é listado no stderr",
    )
    action.add_argument(
        "--estruturar",
        nargs="?",
        const="",
        metavar="CAMPOS",
        help='separa o texto em campos, por exemplo "data, CNPJ, total"; sem nomes, a IA escolhe. '
        "Ponha as imagens antes desta opção",
    )
    group.add_argument(
        "--aceitar-numeros",
        action="store_true",
        help="com --corrigir, aplica também as mudanças em números, datas, valores e códigos",
    )
    group.add_argument(
        "--aceitar-tudo",
        action="store_true",
        help="com --corrigir, usa o texto da IA inteiro, sem conferência",
    )
    add_ai(
        parser,
        "só com --corrigir ou --estruturar, o texto lido e os campos pedidos (nunca a imagem)",
    )
    add_preview(parser)
    add_confirmation(parser)
    cli.add_output(parser)
    return parser


def _check_usage(parser: argparse.ArgumentParser, args: argparse.Namespace) -> str:
    """Recusa combinações sem sentido e devolve o formato da saída."""
    suffix = args.saida.suffix.lower().lstrip(".") if args.saida else ""
    if args.estruturar is None:
        if args.formato == "csv":
            parser.error("--formato csv só vale com --estruturar")
        fmt = args.formato or ("json" if suffix == "json" else "txt")
    else:
        if args.formato == "txt":
            parser.error("--estruturar sai em json ou csv")
        fmt = args.formato or ("csv" if suffix == "csv" else "json")
    if (args.aceitar_numeros or args.aceitar_tudo) and not args.corrigir:
        parser.error("--aceitar-numeros e --aceitar-tudo só valem com --corrigir")
    if (args.ver_envio or args.sem_mascara or args.sim) and not _uses_ai(args):
        parser.error("--ver-envio, --sem-mascara e --sim só valem com --corrigir ou --estruturar")
    return fmt


def _uses_ai(args: argparse.Namespace) -> bool:
    return args.corrigir or args.estruturar is not None


class _Progress:
    """Mostra no stderr cada etapa nova."""

    def __init__(self) -> None:
        self._stage = ""

    def __call__(self, status: logic.Status) -> None:
        if status.stage != self._stage:
            self._stage = status.stage
            print(status.stage, file=sys.stderr, flush=True)


def _read(sources: Sequence[Path], auto_rotate: bool) -> list[logic.Document]:
    """Um documento por arquivo, na ordem pedida; o que não pôde ser lido traz o erro."""
    documents: list[logic.Document | None] = []
    valid = []
    for source in sources:
        try:
            logic.validate([source])
        except logic.OcrError as error:
            documents.append(logic.Document(source.name, error=str(error)))
        else:
            documents.append(None)
            valid.append(source)
    read: list[logic.Document] = []
    if valid:
        try:
            read = logic.extract(valid, auto_rotate=auto_rotate, on_status=_Progress())
        except logic.OcrError as error:
            if len(valid) > 1:  # no lote, só uma falha geral chega aqui
                raise
            read = [logic.Document(valid[0].name, error=str(error))]
    pending = iter(read)
    return [next(pending) if document is None else document for document in documents]


def _visible(text: str, limit: int = 80) -> str:
    """Trecho numa linha só; um caractere de controle poderia mexer no terminal."""
    text = "".join(char if char.isprintable() else "·" for char in text.replace("\n", "↵"))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _warn(warnings: Sequence[str]) -> None:
    for warning in warnings:
        print(f"Aviso: {_visible(warning, 1000)}", file=sys.stderr)


def _correct(args: argparse.Namespace, client: AIClient, request: improve.Request):
    """(texto, aviso de incompleto, código de saída). Código 1 se algum bloco ficou sem resposta."""
    try:
        result = asyncio.run(
            improve.correct(
                client,
                args.modelo,
                request,
                on_progress=lambda n, total: print(f"Pedido {n} de {total}", file=sys.stderr),
            )
        )
    except KeyboardInterrupt:
        if not request.received.replies:
            raise
        print("Cancelado: sai o que já tinha chegado.", file=sys.stderr)
        result = improve.assemble(request)
    allowed = {risk.NUMBER} if args.aceitar_numeros else set()
    refused = {
        index
        for index, reason in result.reasons.items()
        if not args.aceitar_tudo and reason not in allowed
    }
    _warn(result.warnings)
    if refused:
        print("A IA quis mudar, e ficou como estava (compare com a imagem):", file=sys.stderr)
        for index in sorted(refused):
            edit = result.edits[index]
            before, after = _visible(edit.before) or "(nada)", _visible(edit.after) or "(nada)"
            print(f"- “{before}” → “{after}”: {result.reasons[index]}", file=sys.stderr)
    chosen = set(range(len(result.edits))) - refused
    print(
        f"Mudanças aplicadas: {len(chosen)} de {len(result.edits)}. "
        "O texto original está no JSON (--formato json) ou sem --corrigir.",
        file=sys.stderr,
    )
    if args.uso:
        show_usage(result.usage, result.model)
    if result.missing:
        cli.fail("correção incompleta: parte do texto ficou como o OCR leu.")
    return improve.accept(result, chosen), result.partial_note, 1 if result.missing else 0


def _structure(args: argparse.Namespace, client: AIClient, request: improve.Request, fmt: str):
    result = asyncio.run(improve.structure(client, args.modelo, request))
    _warn(result.warnings)
    if args.uso:
        show_usage(result.usage, result.model)
    if fmt == "csv":
        return improve.structured_to_csv(result).encode("utf-8-sig")
    return improve.structured_to_json(result)


def main(argv: list[str] | None = None, client: AIClient | None = None) -> int:
    cli.setup_streams()
    parser = _parser()
    args = parser.parse_args(argv)
    fmt = _check_usage(parser, args)

    def action() -> int:
        cli.check_output(args)
        # Antes da leitura, que demora: sem chave não haveria o que fazer com o texto.
        ai = client_or_env(client) if _uses_ai(args) and not args.ver_envio else None
        documents = _read(args.imagens, not args.sem_girar)
        for document in documents:
            if document.error:
                cli.fail(document.error)
        if all(document.error for document in documents):
            return 1
        found, doubtful = logic.statistics(documents)
        if not found:
            print("Nenhum texto foi encontrado.", file=sys.stderr)
        elif doubtful:
            print(f"{doubtful} trecho(s) com baixa confiança: revise.", file=sys.stderr)
        text = logic.to_text(documents, args.disposicao)
        if not found and args.estruturar is not None:
            return 1
        if not _uses_ai(args) or not found:
            cli.write_output(args, logic.to_json(documents) if fmt == "json" else text)
            return 0
        personal = not args.sem_mascara
        if args.corrigir:
            request = improve.prepare_correction(text, personal=personal)
        else:
            request = improve.prepare_structure(text, args.estruturar, personal=personal)
        if ai is None:
            show_sending(improve.preview(request))
            return 0
        confirm_sending(improve.preview(request), yes=args.sim)
        if not args.corrigir:
            cli.write_output(args, _structure(args, ai, request, fmt))
            return 0
        corrected, note, code = _correct(args, ai, request)
        if fmt == "json":
            corrected = improve.corrected_json(logic.to_json(documents), corrected, note)
        elif note:
            corrected = f"{note}\n\n{corrected}"
        cli.write_output(args, corrected)
        return code

    return cli.run(action, logic.OcrError, improve.InputError, AIError)


if __name__ == "__main__":
    raise SystemExit(main())
