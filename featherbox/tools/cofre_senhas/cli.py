"""Cofre pela linha de comando: ``python -m cofre_senhas.cli listar --dados cofre.json``."""

from __future__ import annotations

import argparse
import ctypes
import getpass
import sys
import unicodedata
import warnings
from dataclasses import replace
from pathlib import Path
from typing import Any

from featherbox_kit import cli
from featherbox_kit.data import JsonData
from featherbox_kit.passwords import PasswordError, check_new, generate

from . import logic

ACCEPT = "entendi"
DELETE = "excluir"
_HIDDEN = "(oculta; use --revelar)"


# -- terminal -----------------------------------------------------------------------
def _is_terminal(stream: Any) -> bool:
    """Uma pessoa está ali. No Windows, isatty() também diz sim para o NUL."""
    try:
        if not stream.isatty():
            return False
        if sys.platform != "win32":
            return True
        import msvcrt

        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(ctypes.c_ulong())))
    except (AttributeError, OSError, ValueError):
        return False


def _secret(question: str) -> str:
    """Senha digitada sem eco. Sem um terminal que permita isso, recusa em vez de mostrá-la."""
    if _is_terminal(sys.stdin):
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                return getpass.getpass(question)
            except (getpass.GetPassWarning, EOFError):
                pass
    raise logic.VaultError("As senhas só podem ser digitadas em um terminal, para não aparecerem.")


def _new_master() -> str:
    password = _secret("Nova senha-mestra (12 caracteres ou mais): ")
    check_new(password, _secret("Repita a nova senha-mestra: "))
    return password


def _item_password(args: argparse.Namespace) -> str:
    """Sorteada ou digitada duas vezes. É a senha de um site: a regra de tamanho é a dele."""
    if args.gerar:
        return generate()
    password = _secret("Senha do item: ")
    if password != _secret("Repita a senha do item: "):
        raise logic.VaultError("A senha e a confirmação estão diferentes.")
    return password


def _confirmed(question: str, word: str) -> bool:
    print(f'{question}\nDigite "{word}" para continuar: ', end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().casefold() == word:
        return True
    print("Nada foi alterado.", file=sys.stderr)
    return False


def _visible(text: str) -> str:
    """Troca por "?" o que mudaria o terminal ou enganaria a leitura."""
    return "".join(
        "?" if unicodedata.category(c)[0] == "C" and c not in "\n\t" else c for c in text
    )


def _one_line(text: str) -> str:
    return " ".join(_visible(text).split())


def _print(text: str) -> None:
    # Sem --saida: um resultado com senhas não deve virar arquivo sem a pessoa perceber.
    sys.stdout.write(text)
    sys.stdout.flush()


# -- cofre --------------------------------------------------------------------------
def _existing(args: argparse.Namespace) -> logic.Vault:
    if not args.dados.is_file():  # JsonData trataria como um cofre ainda não criado
        raise logic.VaultError(f"O arquivo do cofre não existe: {args.dados}")
    return logic.Vault(JsonData(args.dados))


def _opened(args: argparse.Namespace) -> logic.Vault:
    vault = _existing(args)
    vault.unlock(_secret("Senha-mestra: "))
    if vault.unreadable:
        print(
            f"Atenção: {vault.unreadable} item(ns) danificado(s) não aparecem na lista. "
            "Eles continuam no arquivo; restaure uma cópia para recuperá-los.",
            file=sys.stderr,
        )
    return vault


def _find(vault: logic.Vault, wanted: str) -> logic.Entry:
    """O item com esse id ou, se só um o tiver, com esse título."""
    entries = vault.entries()
    found = [entry for entry in entries if entry.id == wanted] or [
        entry for entry in entries if entry.title.casefold() == wanted.casefold()
    ]
    if not found:
        raise logic.VaultError("Nenhum item tem esse id ou título.")
    if len(found) > 1:
        ids = ", ".join(entry.id for entry in found)
        raise logic.VaultError(f"Mais de um item tem esse título; use o id: {ids}")
    return found[0]


# -- comandos -----------------------------------------------------------------------
def _create(args: argparse.Namespace) -> int:
    vault = logic.Vault(JsonData(args.dados))
    if vault.exists:
        raise logic.VaultError("Já existe um cofre nesse arquivo.")
    warning = (
        "ATENÇÃO: não há como recuperar a senha-mestra. Se você a esquecer, tudo o que estiver no "
        "cofre estará perdido para sempre."
    )
    if not _confirmed(warning, ACCEPT):
        return 1
    vault.create(_new_master())
    print(f"Cofre criado em {args.dados}", file=sys.stderr)
    return 0


def _list(args: argparse.Namespace) -> int:
    found = _opened(args).search(" ".join(getattr(args, "termos", [])))
    _print(
        "".join(
            f"{entry.id}  {_one_line(entry.title)}"
            + (f"  ({_one_line(entry.username)})" if entry.username else "")
            + "\n"
            for entry in found
        )
    )
    if not found:
        print("Nada encontrado.", file=sys.stderr)
    return 0


def _show(args: argparse.Namespace) -> int:
    entry = _find(_opened(args), args.item)
    lines = [
        f"Id: {entry.id}",
        f"Título: {_one_line(entry.title)}",
        f"Usuário: {_one_line(entry.username)}",
        f"Endereço: {_one_line(entry.url)}",
        f"Senha: {entry.password if args.revelar else _HIDDEN}",
    ]
    if entry.notes:  # podem conter códigos de recuperação
        lines.append(f"Anotações: {_visible(entry.notes) if args.revelar else _HIDDEN}")
    _print("\n".join(lines) + "\n")
    return 0


def _add(args: argparse.Namespace) -> int:
    vault = _opened(args)
    entry = vault.add(
        logic.Entry(
            id="",
            title=args.titulo,
            username=args.usuario or "",
            url=args.endereco or "",
            password=_item_password(args),
            notes=_secret("Anotações: ") if args.anotacoes else "",
        )
    )
    _print(f"{entry.id}\n")
    print("Item guardado.", file=sys.stderr)
    return 0


def _edit(args: argparse.Namespace) -> int:
    vault = _opened(args)
    entry = _find(vault, args.item)
    options = {"title": args.titulo, "username": args.usuario, "url": args.endereco}
    changes = {name: value for name, value in options.items() if value is not None}
    if args.senha or args.gerar:
        changes["password"] = _item_password(args)
    if args.anotacoes:
        changes["notes"] = _secret("Anotações (substituem as atuais): ")
    vault.update(replace(entry, **changes))
    print("Item alterado.", file=sys.stderr)
    return 0


def _delete(args: argparse.Namespace) -> int:
    vault = _opened(args)
    entry = _find(vault, args.item)
    if not _confirmed(f"Excluir de vez o item {_one_line(entry.title)} ({entry.id})?", DELETE):
        return 1
    vault.remove(entry.id)
    print("Item excluído.", file=sys.stderr)
    return 0


def _change_password(args: argparse.Namespace) -> int:
    vault = _existing(args)
    current = _secret("Senha-mestra atual: ")
    vault.unlock(current)  # antes de pedir a nova, para um engano aparecer logo
    print(
        "Atenção: cópias antigas do arquivo continuam abrindo com a senha antiga.",
        file=sys.stderr,
    )
    vault.change_password(current, _new_master())
    print("Senha-mestra trocada.", file=sys.stderr)
    return 0


def _generate(args: argparse.Namespace) -> int:
    password = generate(
        args.tamanho,
        lower=not args.sem_minusculas,
        upper=not args.sem_maiusculas,
        digits=not args.sem_numeros,
        symbols=not args.sem_simbolos,
        avoid_ambiguous=args.sem_ambiguos,
    )
    _print(f"{password}\n")
    return 0


# -- opções -------------------------------------------------------------------------
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cofre de senhas em um arquivo, cifrado com uma senha-mestra.",
        epilog=(
            "O arquivo de --dados é um JSON comum, que o kit não cifra; neste cofre, porém, cada "
            "item já chega cifrado a ele, inclusive o título. Guarde cópias e, em pasta "
            "sincronizada, use-o em um computador de cada vez. As senhas são sempre digitadas "
            "sem aparecer: não há opção nem variável de ambiente para elas."
        ),
    )
    commands = parser.add_subparsers(dest="acao", required=True, metavar="ação")

    def command(name: str, function: Any, text: str) -> argparse.ArgumentParser:
        added = commands.add_parser(name, help=text, description=text)
        added.add_argument(
            "--dados", type=Path, required=True, metavar="ARQUIVO.json", help="arquivo do cofre"
        )
        added.set_defaults(run=function)
        return added

    command("criar", _create, "cria um cofre vazio")
    command("listar", _list, "lista id, título e usuário de todos os itens")
    search = command("buscar", _list, "lista os itens com todas as palavras; não procura em senhas")
    search.add_argument("termos", nargs="+")

    show = command("mostrar", _show, "mostra um item, sem a senha nem as anotações")
    show.add_argument("item", help="id ou título")
    show.add_argument(
        "--revelar", action="store_true", help="escreve também a senha e as anotações na tela"
    )

    add = command("adicionar", _add, "guarda um item novo e escreve o id dele")
    add.add_argument("--titulo", required=True)
    edit = command("editar", _edit, "altera só os campos indicados de um item")
    edit.add_argument("item", help="id ou título")
    edit.add_argument("--titulo")
    for item in (add, edit):
        item.add_argument("--usuario")
        item.add_argument("--endereco")
        item.add_argument(
            "--anotacoes", action="store_true", help="pede as anotações, em uma linha e sem eco"
        )
    add.add_argument(
        "--gerar", action="store_true", help="sorteia a senha em vez de pedi-la; não a mostra"
    )
    password = edit.add_mutually_exclusive_group()
    password.add_argument("--senha", action="store_true", help="pede a senha nova, sem eco")
    password.add_argument("--gerar", action="store_true", help="sorteia a senha nova")
    edit.set_defaults(edit=edit)

    delete = command("excluir", _delete, "exclui um item de vez, depois de confirmar")
    delete.add_argument("item", help="id ou título")

    command("trocar-senha", _change_password, "troca a senha-mestra")

    text = "sorteia uma senha e a escreve na tela; não usa o cofre"
    generator = commands.add_parser("gerar", help=text, description=text)
    generator.add_argument("--tamanho", type=int, default=20, help="de 8 a 128 (padrão: 20)")
    generator.add_argument("--sem-minusculas", action="store_true")
    generator.add_argument("--sem-maiusculas", action="store_true")
    generator.add_argument("--sem-numeros", action="store_true")
    generator.add_argument("--sem-simbolos", action="store_true")
    generator.add_argument(
        "--sem-ambiguos", action="store_true", help="evita caracteres parecidos, como 0 e O"
    )
    generator.set_defaults(run=_generate)
    return parser


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)
    if "edit" in args and not (
        args.senha
        or args.gerar
        or args.anotacoes
        or any(value is not None for value in (args.titulo, args.usuario, args.endereco))
    ):
        args.edit.error("indique o que alterar")
    return cli.run(lambda: args.run(args), logic.VaultError, PasswordError)


if __name__ == "__main__":
    raise SystemExit(main())
