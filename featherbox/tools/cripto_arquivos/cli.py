"""Criptografa arquivos e pastas: ``python -m cripto_arquivos.cli criptografar foto.png``.

A senha é digitada no terminal ou lida da entrada padrão. Nunca é aceita como argumento nem em
variável de ambiente, onde outros programas a veriam.
"""

from __future__ import annotations

import argparse
import getpass
import sys
import warnings
from collections.abc import Callable
from pathlib import Path

from featherbox_kit import cli
from featherbox_kit.files import check_destination
from featherbox_kit.passwords import PasswordError, check_new

from . import folders, logic
from .age_format import AgeError, HighCost

LOST_PASSWORD = "Atenção: se você perder esta senha, ninguém recupera o conteúdo."
_SHOWN = 20  # itens deixados de fora que aparecem um a um


# -- senha --------------------------------------------------------------------------
def _password(args: argparse.Namespace, *, new: bool) -> str:
    if args.senha_na_entrada:
        password = _password_from_stdin()
        confirmation = password
    else:
        password = _typed("Senha nova (12 caracteres ou mais): " if new else "Senha: ")
        confirmation = _typed("Repita a senha: ") if new else password
    if new:
        check_new(password, confirmation)
    elif not password:
        raise PasswordError("Digite a senha.")
    return password


def _password_from_stdin() -> str:
    line = sys.stdin.buffer.readline()
    try:
        return line.decode("utf-8-sig").rstrip("\r\n")
    except UnicodeDecodeError:
        pass  # a exceção traz a senha; o erro abaixo sai sem ela
    raise PasswordError("A senha recebida não está em UTF-8.")


def _typed(question: str) -> str:
    """Sem eco. Se o terminal não permitir, recusa em vez de mostrar a senha."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(question)
        except (getpass.GetPassWarning, EOFError):
            pass
    raise PasswordError("Abra em um terminal para digitar a senha, ou use --senha-na-entrada.")


# -- comandos -----------------------------------------------------------------------
def _encrypt(args: argparse.Namespace) -> None:
    source: Path = args.origem
    folder = source.is_dir()
    module = folders if folder else logic
    destination = args.saida or _beside(source, module.encrypted_name(source))
    check_destination(destination, replace=args.substituir)
    _warn(LOST_PASSWORD)
    password = _password(args, new=True)

    def work(job: logic.Job) -> list[str] | None:
        return module.save_encrypted(
            source, destination, password, replace=args.substituir, job=job
        )

    skipped = _follow(work)
    if skipped:
        _warn(f"Ficaram de fora {len(skipped)} link(s) ou item(ns) especial(is):")
        for name in skipped[:_SHOWN]:
            _warn(f"  {name}")
        if len(skipped) > _SHOWN:
            _warn(f"  … e mais {len(skipped) - _SHOWN}")
    _warn(f"Salvo em {destination}")
    _warn("O original não foi alterado e continua legível no disco. O nome do arquivo é visível.")


def _decrypt(args: argparse.Namespace) -> None:
    source: Path = args.origem
    folder = args.pasta or (folders.is_folder(source) and not args.sem_extrair)
    if folder and args.substituir:
        args.parser.error("--substituir só vale para arquivo; uma pasta existente nunca é trocada")
    module = folders if folder else logic
    destination = args.saida or _beside(source, module.decrypted_name(source))
    if not folder:
        check_destination(destination, replace=args.substituir)
    found = logic.leftovers(destination.parent) if destination.parent.is_dir() else []
    if found:
        _warn("Há sobras de uma operação interrompida, que podem ter conteúdo decifrado:")
        for path in found[:_SHOWN]:
            _warn(f"  {path}")
        _warn("Se nenhuma operação estiver em andamento, apague-as.")
    password = _password(args, new=False)

    def work(job: logic.Job, allow: bool) -> None:
        options = {} if folder else {"replace": args.substituir}
        module.save_decrypted(
            source, destination, password, job=job, allow_high_cost=allow, **options
        )

    try:
        _follow(lambda job: work(job, args.aceitar_memoria_alta))
    except HighCost as error:
        if args.senha_na_entrada or not _accepts(str(error)):
            raise AgeError(f"{error} Para aceitar, use --aceitar-memoria-alta.") from None
        _follow(lambda job: work(job, True))
    _warn(f"Salvo em {destination}")


def _beside(source: Path, name: str) -> Path:
    return source.resolve().parent / name


def _accepts(message: str) -> bool:
    _warn(f"{message} O computador pode ficar lento.")
    print("Continuar? [s/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("s", "sim")


def _follow[T](work: Callable[[logic.Job], T]) -> T:
    job = logic.Job()
    return cli.follow(lambda: work(job), job.cancel, lambda: job.state, show_zero=False)


def _warn(message: str) -> None:
    print(message, file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Criptografa arquivos e pastas com senha, no formato público age. Tudo é feito "
        "neste computador, e o original nunca é alterado nem apagado.",
        epilog=LOST_PASSWORD,
    )
    commands = parser.add_subparsers(dest="comando", required=True)
    encrypt = commands.add_parser("criptografar", help="cria um arquivo .age")
    encrypt.add_argument("origem", type=Path, help="arquivo ou pasta")
    decrypt = commands.add_parser("descriptografar", help="abre um arquivo .age")
    decrypt.add_argument("origem", type=Path, help="arquivo .age")
    kind = decrypt.add_mutually_exclusive_group()
    kind.add_argument(
        "--pasta", action="store_true", help="extrai como pasta, mesmo sem o nome .tar.age"
    )
    kind.add_argument(
        "--sem-extrair", action="store_true", help="de um .tar.age, salva só o arquivo .tar"
    )
    decrypt.add_argument(
        "--aceitar-memoria-alta",
        action="store_true",
        help="abre sem perguntar um arquivo que exija mais de 1 GiB de memória",
    )
    for command, run in ((encrypt, _encrypt), (decrypt, _decrypt)):
        command.add_argument(
            "--saida", type=Path, help="o que criar; sem ela, fica ao lado do original"
        )
        command.add_argument(
            "--substituir", action="store_true", help="permite trocar um arquivo que já existe"
        )
        command.add_argument(
            "--senha-na-entrada",
            action="store_true",
            help="lê a senha da primeira linha da entrada padrão, em UTF-8",
        )
        command.set_defaults(run=run, parser=command)
    return parser


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    args = _parser().parse_args(argv)

    def action() -> int | None:
        try:
            args.run(args)
        except FileExistsError:
            raise  # o kit explica o --substituir
        except OSError as error:
            return cli.fail(logic.explain(error))

    return cli.run(action, AgeError, PasswordError)


if __name__ == "__main__":
    raise SystemExit(main())
