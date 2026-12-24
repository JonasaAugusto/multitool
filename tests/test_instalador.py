"""Instalador e desinstalador, com um programa falso e sem tocar no Featherbox de verdade.

Só a compilação de TESTE roda aqui: outra chave de registro, atalhos dentro da própria pasta e raiz
escolhida pelo teste. Tudo em modo silencioso e em outra área de trabalho. O NSIS precisa já estar
em build/nsis (ou em FEATHERBOX_NSIS): nenhum teste baixa nada.
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import winreg
from collections.abc import Sequence
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "instalador.ps1"
SOURCE = ROOT / "packaging" / "instalador.nsi"
NSIS = Path(os.environ.get("FEATHERBOX_NSIS") or ROOT / "build" / "nsis")
POWERSHELL = Path(os.environ["SystemRoot"], r"System32\WindowsPowerShell\v1.0\powershell.exe")
ID = f"pytest-{uuid.uuid4().hex[:8]}"
KEY = rf"Software\Featherbox-Teste-{ID}"
REAL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Featherbox"

needs_nsis = pytest.mark.skipif(
    not (NSIS / "nsis-3.13.zip").is_file(),
    reason="falta o NSIS: rode scripts/instalador.ps1 uma vez ou indique FEATHERBOX_NSIS",
)

_spec = importlib.util.spec_from_file_location("executavel", ROOT / "scripts" / "executavel.py")
executavel = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("executavel", executavel)
_spec.loader.exec_module(executavel)

# Responde à conferência com o número de codigo.txt; aberto, anota a versão e a pasta corrente.
FAKE = r"""
Unicode true
SilentInstall silent
RequestExecutionLevel user
OutFile "${SAIDA}"
!include FileFunc.nsh
!include LogicLib.nsh
Section
  ${GetParameters} $0
  ${If} $0 == "--conferir-instalacao"
    FileOpen $1 "$EXEDIR\codigo.txt" r
    FileRead $1 $2
    FileClose $1
    ${If} $2 == "trava"
      Sleep 60000
    ${EndIf}
    SetErrorLevel $2
    Quit
  ${EndIf}
  FileOpen $1 "$EXEDIR\_internal\versao.txt" r
  FileRead $1 $2
  FileClose $1
  System::Call 'kernel32::GetCurrentDirectoryW(i ${NSIS_MAX_STRLEN}, w .r3)'
  ReadEnvStr $4 FEATHERBOX_DATA_DIR
  FileOpen $1 "$4\aberto.txt" a
  FileSeek $1 0 END
  FileWriteUTF16LE $1 "$2|$3$\n"
  FileClose $1
  ReadEnvStr $5 FEATHERBOX_FALSO_FICAR
  Sleep $5
SectionEnd
"""


def powershell(*arguments: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
        + ["-File", SCRIPT, *map(str, arguments)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def tree(folder: Path) -> dict[str, str]:
    """{arquivo: SHA-256}; as pastas entram com valor vazio."""
    return {
        path.relative_to(folder).as_posix(): (
            "" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
        )
        for path in folder.rglob("*")
    }


# -- o que é do usuário não muda ---------------------------------------------------
def _special(folder: int) -> Path:
    buffer = ctypes.create_unicode_buffer(260)
    assert ctypes.windll.shell32.SHGetFolderPathW(None, folder, None, 0, buffer) == 0
    return Path(buffer.value)


def _real_state() -> list[object]:
    """Só existência e data: nada é aberto."""
    state: list[object] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REAL_KEY) as key:
            state.append(winreg.QueryInfoKey(key)[2])
    except FileNotFoundError:
        state.append(None)
    for path in (
        _special(0x10) / "Featherbox.lnk",  # Área de Trabalho
        _special(0x02) / "Featherbox.lnk",  # menu Iniciar
        _special(0x1C) / "Programs" / "Featherbox",
    ):
        try:
            state.append(path.stat().st_mtime_ns)
        except FileNotFoundError:
            state.append(None)
    return state


@pytest.fixture(scope="module", autouse=True)
def real_things_do_not_change():
    before = _real_state()
    yield
    assert _real_state() == before


@pytest.fixture(autouse=True)
def test_key_is_removed():
    yield
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
    except FileNotFoundError:
        pass


# -- pacotes e instaladores ----------------------------------------------------------
@pytest.fixture(scope="module")
def setups(tmp_path_factory):
    """Gera, uma vez cada, o instalador da versão pedida."""
    base = tmp_path_factory.mktemp("setup")
    made: dict[tuple[object, ...], Path] = {}
    noise = os.urandom(3_000_000)

    def fake_program() -> Path:
        program = base / "falso.exe"
        if not program.exists():
            script = base / "falso.nsi"
            script.write_text(FAKE, "utf-8-sig")
            [makensis] = (NSIS / "nsis-3.13").glob("*/makensis.exe")
            subprocess.run(
                [makensis, "/V2", f"/DSAIDA={program}", script],
                check=True,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        return program

    def make(version: str, answer: str = "0", size_kb: int = 0) -> Path:
        key = (version, answer, size_kb)
        if key in made:
            return made[key]
        folder = base / f"v{len(made)}"
        package = folder / "pacote"
        (package / "_internal" / "acentuação e espaço").mkdir(parents=True)
        (package / "_internal" / "vazia").mkdir()
        (package / "codigo.txt").write_text(answer, "utf-8")
        (package / "_internal" / "versao.txt").write_text(version, "utf-8")
        (package / "_internal" / "acentuação e espaço" / "maçã.bin").write_bytes(noise)
        (package / "Featherbox.exe").write_bytes(b"MZ")
        if not (NSIS / "nsis-3.13").is_dir():  # a primeira geração é que extrai o NSIS
            powershell("-Pacote", package, "-Saida", folder, "-Teste", ID, "-Nsis", NSIS)
        shutil.copyfile(fake_program(), package / "Featherbox.exe")
        done = powershell(
            *("-Pacote", package, "-Saida", folder, "-Teste", ID, "-Nsis", NSIS),
            *("-Versao", version, "-TamanhoKB", size_kb),
        )
        assert done.returncode == 0, done.stdout + done.stderr
        report = json.loads(done.stdout.strip().splitlines()[-1])
        setup = folder / "Featherbox-Setup.exe"
        assert report == {
            "version": version,
            "size": setup.stat().st_size,
            "installed_size": sum(f.stat().st_size for f in package.rglob("*") if f.is_file()),
            "sha256": hashlib.sha256(setup.read_bytes()).hexdigest(),
        }
        made[key] = setup
        return setup

    return make


class Computer:
    """Um usuário inventado: pasta de instalação, dados e ambiente, tudo em pasta temporária."""

    def __init__(self, folder: Path) -> None:
        self.home = folder / "José da Silva"
        self.env = executavel.isolated_environment(self.home)
        self.root = self.home / "local" / "Programas de José" / "Featherbox"
        self.app = self.root / "app"
        self.data = self.home / "local" / "Featherbox"
        (self.data / "blobs").mkdir(parents=True)
        (self.data / "featherbox.duckdb").write_bytes(os.urandom(5000))
        (self.data / "blobs" / "ação.bin").write_bytes(b"conteudo")
        self.data_before = tree(self.data)

    def command(self, setup: Path, *options: str) -> list[str]:
        # /D= é o último argumento e vai sem aspas, mesmo com espaço no caminho.
        return [str(setup), "/S", *options, *f"/D={self.root}".split(" ")]

    def start(self, command: Sequence[str], **extra: str):
        return executavel.opened(command, self.env | extra, self.home)

    def finish(self, running, seconds: float = 60) -> int:
        end = time.monotonic() + seconds
        while running.alive():
            assert time.monotonic() < end, "não terminou a tempo"
            time.sleep(0.02)
        return running.exit_code()

    def install(self, setup: Path, *options: str, **extra: str) -> int:
        extra = {"FEATHERBOX_TESTE_ESPERA": "3"} | extra
        with self.start(self.command(setup, *options), **extra) as running:
            code = self.finish(running)
            if "/PASSIVO" in options:  # o app reaberto é encerrado junto com o grupo
                self.wait_opened()
        assert tree(self.data) == self.data_before
        return code

    def uninstall(self, **extra: str) -> int:
        """Pela cópia, como o Windows faz, para ter o código de saída."""
        copy = self.home / "temp" / "un.exe"
        shutil.copyfile(self.root / "Desinstalar.exe", copy)
        extra = {"FEATHERBOX_TESTE_ESPERA": "1"} | extra
        command = [str(copy), "/S", *f"_?={self.root}".split(" ")]
        with self.start(command, **extra) as running:
            code = self.finish(running)
        assert tree(self.data) == self.data_before
        return code

    def wait_opened(self) -> None:
        end = time.monotonic() + 3
        while time.monotonic() < end and not self.opened():
            time.sleep(0.05)

    def opened(self) -> list[tuple[str, str]]:
        """(versão, pasta corrente) de cada vez que o app abriu."""
        file = self.home / "dados" / "aberto.txt"
        if not file.exists():
            return []
        lines = file.read_text("utf-16-le").splitlines()
        return [tuple(line.split("|")) for line in lines]

    def version(self) -> str:
        running = (self.app / "_internal" / "versao.txt").read_text("utf-8")
        assert json.loads((self.root / "instalado.json").read_text("utf-8")) == {
            "format": 1,
            "version": running,
        }
        return running

    def leftovers(self) -> set[str]:
        return {path.name for path in self.root.iterdir()} - {
            *("app", "instalado.json", "Desinstalar.exe", "atalhos")
        }


@pytest.fixture
def computer(tmp_path):
    return Computer(tmp_path)


def registered() -> dict[str, object] | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            count = winreg.QueryInfoKey(key)[1]
            return {
                name: value for name, value, _ in (winreg.EnumValue(key, i) for i in range(count))
            }
    except FileNotFoundError:
        return None


# -- geração -------------------------------------------------------------------------
@pytest.fixture
def package(tmp_path):
    folder = tmp_path / "pacote"
    folder.mkdir()
    (folder / "Featherbox.exe").write_bytes(b"MZ")
    return folder


def test_a_different_nsis_is_refused_before_extracting(tmp_path, package):
    tools = tmp_path / "nsis"
    tools.mkdir()
    (tools / "nsis-3.13.zip").write_bytes(b"PK adulterado")
    done = powershell("-Pacote", package, "-Saida", tmp_path / "saida", "-Nsis", tools)
    assert done.returncode != 0 and "SHA-256 diferente" in done.stderr
    assert [path.name for path in tools.iterdir()] == ["nsis-3.13.zip"]
    assert not (tmp_path / "saida").exists()


def test_keys_never_go_into_the_package(tmp_path, package):
    (package / "_internal").mkdir()
    (package / "_internal" / ".env").write_text("INVENTADA=1", "utf-8")
    done = powershell("-Pacote", package, "-Saida", tmp_path, "-Nsis", tmp_path / "nsis")
    assert done.returncode != 0 and ".env" in done.stderr
    assert not (tmp_path / "nsis").exists()


@pytest.mark.parametrize("option", [("-Versao", "9.9.9"), ("-TamanhoKB", "5")])
def test_invented_values_need_the_test_build(tmp_path, package, option):
    done = powershell("-Pacote", package, "-Saida", tmp_path, *option)
    assert done.returncode != 0 and "-Teste" in done.stderr


@needs_nsis
def test_the_test_build_does_not_reach_the_real_places(setups, tmp_path):
    setups("1.0.0")
    [makensis] = (NSIS / "nsis-3.13").glob("*/makensis.exe")

    def expanded(*options: str) -> str:
        arguments = ["/V1", "/PPO", "/INPUTCHARSET", "UTF8", "/OUTPUTCHARSET", "UTF8"]
        defines = ["/DVERSAO=1.0.0", f"/DPACOTE={tmp_path}", "/DSAIDA=x.exe", "/DTAMANHO_KB=1"]
        text = subprocess.run(
            [makensis, *arguments, *defines, *options, SOURCE],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout
        assert "WriteUninstaller" in text
        return text

    real = ("$SMPROGRAMS", "$DESKTOP", r"CurrentVersion\Uninstall\Featherbox")
    normal, test = expanded(), expanded(f"/DTESTE={ID}")
    assert all(place in normal for place in real)
    assert not [place for place in real if place in test]
    # E as falhas provocadas não existem na forma que as pessoas recebem.
    assert "FEATHERBOX_TESTE" in test and "FEATHERBOX_TESTE" not in normal
    assert "RequestExecutionLevel user" in normal


@needs_nsis
def test_the_normal_build_compiles_without_warnings(setups, tmp_path):
    """Só compila: ela nunca é aberta aqui."""
    package = setups("1.0.0").parent / "pacote"
    done = powershell("-Pacote", package, "-Saida", tmp_path, "-Nsis", NSIS)
    assert done.returncode == 0, done.stdout + done.stderr
    from featherbox import __version__

    assert json.loads(done.stdout.strip().splitlines()[-1])["version"] == __version__


@needs_nsis
def test_the_test_build_refuses_the_real_folders(setups, computer):
    setup = setups("1.0.0")
    real = _special(0x1C)
    wrong = [
        ([str(setup), "/S"], {}),
        ([str(setup), "/S", *f"/D={real / 'Programs' / 'Featherbox'}".split(" ")], {}),
        (computer.command(setup), {"LOCALAPPDATA": str(real)}),
    ]
    for command, extra in wrong:
        with computer.start(command, **extra) as running:
            assert computer.finish(running) == 2
    assert not computer.root.exists() and registered() is None


# -- instalar, atualizar e desinstalar --------------------------------------------------
@needs_nsis
def test_install_update_and_uninstall(setups, computer):
    first, second = setups("1.0.0"), setups("1.1.0")
    assert computer.install(first) == 0
    assert computer.version() == "1.0.0" and not computer.leftovers()
    assert tree(computer.app) == tree(first.parent / "pacote")
    assert computer.opened() == []  # /S não abre o app
    values = registered()
    assert values["DisplayVersion"] == "1.0.0" and values["EstimatedSize"] > 2900
    assert values["UninstallString"] == f'"{computer.root}\\Desinstalar.exe"'
    menu, area = (
        computer.root / "atalhos" / place / "Featherbox.lnk" for place in ("menu", "area")
    )
    assert menu.is_file() and area.is_file()

    area.unlink()  # quem apagou o atalho não o recebe de volta
    assert computer.install(second, "/PASSIVO") == 0
    assert computer.version() == "1.1.0" and registered()["DisplayVersion"] == "1.1.0"
    assert menu.is_file() and not area.exists()
    # A anterior fica até a nova abrir bem; quem a apaga é o app.
    assert computer.leftovers() == {"anterior"}
    assert tree(computer.root / "anterior") == tree(first.parent / "pacote")
    [(version, folder)] = computer.opened()
    assert version == "1.1.0" and not Path(folder).is_relative_to(computer.root)

    assert computer.install(second) == 0  # a mesma versão, por cima
    assert computer.uninstall() == 0
    assert not computer.root.exists() and registered() is None


@needs_nsis
def test_the_uninstaller_removes_itself(setups, computer):
    assert computer.install(setups("1.0.0")) == 0
    with computer.start([str(computer.root / "Desinstalar.exe"), "/S"]) as running:
        end = time.monotonic() + 30
        while running.pids() and time.monotonic() < end:
            time.sleep(0.05)
    assert not computer.root.exists() and registered() is None
    assert tree(computer.data) == computer.data_before


@needs_nsis
def test_uninstalling_keeps_what_is_not_ours(setups, computer):
    assert computer.install(setups("1.0.0")) == 0
    (computer.root / "minhas notas.txt").write_text("fica", "utf-8")
    other = computer.home / "outra cópia.exe"
    other.write_bytes(b"MZ")
    link = computer.root / "atalhos" / "area" / "Featherbox.lnk"
    script = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK);"
    subprocess.run(
        [POWERSHELL, "-NoProfile", "-Command", script + "$s.TargetPath=$env:ALVO;$s.Save()"],
        env=os.environ | {"LINK": str(link), "ALVO": str(other)},
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert computer.uninstall() == 0
    left = {path.name for path in computer.root.rglob("*") if path.is_file()}
    assert left == {"minhas notas.txt", "Featherbox.lnk"} and link.is_file()


@needs_nsis
def test_keys_beside_the_program_survive_the_update(setups, computer):
    assert computer.install(setups("1.0.0")) == 0
    (computer.app / ".env").write_text("CHAVE_INVENTADA=ção", "utf-8")
    assert computer.install(setups("1.1.0")) == 0
    assert computer.version() == "1.1.0"
    assert (computer.app / ".env").read_text("utf-8") == "CHAVE_INVENTADA=ção"


# -- app aberto -------------------------------------------------------------------------
@needs_nsis
def test_open_app_is_never_closed_or_replaced(setups, computer):
    assert computer.install(setups("1.0.0")) == 0
    before = tree(computer.app)
    program = [str(computer.app / "Featherbox.exe")]
    with computer.start(program, FEATHERBOX_FALSO_FICAR="60000") as app:
        computer.wait_opened()
        assert computer.install(setups("1.1.0"), "/PASSIVO", FEATHERBOX_TESTE_ESPERA="1") == 3
        assert computer.uninstall() == 3
        assert app.alive()
    assert tree(computer.app) == before and not computer.leftovers()
    assert len(computer.opened()) == 1  # já estava aberto: não é aberto de novo


@needs_nsis
def test_program_without_open_files_is_also_noticed(setups, computer):
    """O programa falso mantém o próprio arquivo aberto; um comum, como o ping, não."""
    assert computer.install(setups("1.0.0")) == 0
    ping = Path(os.environ["SystemRoot"], "System32", "PING.EXE")
    shutil.copyfile(ping, computer.app / "Featherbox.exe")
    before = tree(computer.app)
    with computer.start([str(computer.app / "Featherbox.exe"), "-n", "60", "127.0.0.1"]) as app:
        assert computer.install(setups("1.1.0"), FEATHERBOX_TESTE_ESPERA="1") == 3
        assert app.alive()
    assert tree(computer.app) == before and not computer.leftovers()


@needs_nsis
def test_the_update_waits_for_the_app_to_close(setups, computer):
    assert computer.install(setups("1.0.0")) == 0
    program = [str(computer.app / "Featherbox.exe")]
    with computer.start(program, FEATHERBOX_FALSO_FICAR="60000") as app:
        computer.wait_opened()
        command = computer.command(setups("1.1.0"))
        with computer.start(command, FEATHERBOX_TESTE_ESPERA="60") as setup:
            end = time.monotonic() + 30
            while not (computer.root / "nova" / "codigo.txt").exists():
                assert time.monotonic() < end
                time.sleep(0.05)
            time.sleep(3)
            assert setup.alive() and computer.version() == "1.0.0"
            app.end()
            assert computer.finish(setup) == 0
    assert computer.version() == "1.1.0"


# -- pacotes recusados -------------------------------------------------------------------
@needs_nsis
@pytest.mark.parametrize(
    ("version", "answer", "size_kb", "code"),
    [
        ("1.2.0", "1", 0, 6),
        ("1.2.0", "trava", 0, 6),
        ("0.9.9", "0", 0, 5),
        ("1.3.0", "0", 900_000_000, 4),
    ],
    ids=["não abre", "trava ao abrir", "mais antiga", "sem espaço"],
)
def test_refused_package_keeps_the_version_in_use(setups, computer, version, answer, size_kb, code):
    assert computer.install(setups("1.0.0")) == 0
    before = tree(computer.root)
    assert computer.install(setups(version, answer, size_kb), "/PASSIVO") == code
    assert tree(computer.root) == before and computer.version() == "1.0.0"
    assert [version for version, _ in computer.opened()] == ["1.0.0"]  # a de antes é reaberta


@needs_nsis
def test_refused_first_install_leaves_nothing(setups, computer):
    assert computer.install(setups("1.2.0", "1")) == 6
    assert not computer.root.exists() and registered() is None


@needs_nsis
def test_newer_version_with_more_digits_is_newer(setups, computer):
    assert computer.install(setups("1.9.0")) == 0
    assert computer.install(setups("1.10.0")) == 0
    assert computer.install(setups("1.9.0")) == 5
    assert computer.version() == "1.10.0"


@needs_nsis
def test_damaged_setup_changes_nothing(setups, computer, tmp_path):
    assert computer.install(setups("1.0.0")) == 0
    before = tree(computer.root)
    content = bytearray(setups("1.1.0").read_bytes())
    content[len(content) // 2] ^= 0xFF
    damaged, cut = tmp_path / "trocado.exe", tmp_path / "cortado.exe"
    damaged.write_bytes(content)
    cut.write_bytes(content[: len(content) // 2])
    for setup in (damaged, cut):
        assert computer.install(setup) not in (0, None)
        assert tree(computer.root) == before


# -- falhas e quedas ----------------------------------------------------------------------
@needs_nsis
@pytest.mark.parametrize("step", ["extracao", "fatal", "registro"])
@pytest.mark.parametrize("updating", [True, False], ids=["atualizando", "instalando"])
def test_failed_step_gives_the_old_version_back(setups, computer, step, updating):
    if updating:
        assert computer.install(setups("1.0.0")) == 0
        before = tree(computer.root)
    options = ["/PASSIVO"] if updating else []
    code = computer.install(setups("1.1.0"), *options, FEATHERBOX_TESTE_FALHA=step)
    assert code == 2
    if updating:
        assert tree(computer.root) == before
        assert [version for version, _ in computer.opened()] == ["1.0.0"]
    else:
        assert not computer.root.exists() and registered() is None


@needs_nsis
@pytest.mark.parametrize("released", [True, False], ids=["solta logo", "presa até o fim"])
def test_new_folder_in_use_at_the_swap(setups, computer, released):
    """Falha de verdade na segunda renomeação: há um arquivo aberto dentro da pasta nova."""
    assert computer.install(setups("1.0.0")) == 0
    before = tree(computer.app)
    program = [str(computer.app / "Featherbox.exe")]
    with computer.start(program, FEATHERBOX_FALSO_FICAR="60000") as app:
        computer.wait_opened()
        command = computer.command(setups("1.1.0"))
        with computer.start(command, FEATHERBOX_TESTE_ESPERA="60") as setup:
            time.sleep(4)  # já conferiu a versão nova e espera o app fechar
            with (computer.root / "nova" / "codigo.txt").open("rb"):
                app.end()
                end = time.monotonic() + 20
                while computer.app.exists():
                    assert time.monotonic() < end
                    time.sleep(0.01)
                if released:  # como um antivírus que acaba de ler
                    time.sleep(1)
                else:
                    computer.finish(setup)
            code = computer.finish(setup)
    if released:
        assert code == 0 and computer.version() == "1.1.0"
    else:
        assert code == 2 and computer.version() == "1.0.0"
        assert tree(computer.app) == before and not (computer.root / "anterior").exists()
        assert computer.install(setups("1.1.0")) == 0  # e a próxima tentativa termina bem
        assert computer.version() == "1.1.0" and computer.leftovers() == {"anterior"}


@needs_nsis
def test_file_that_cannot_be_written_undoes_the_update(setups, computer):
    """Falha de verdade na gravação: o nome completo de um dos arquivos não cabe no Windows."""
    computer.root = Path(str(computer.root) + "x" * (222 - len(str(computer.root))))
    computer.app = computer.root / "app"
    assert computer.install(setups("1.1.0")) == 2
    assert not computer.root.exists()


@needs_nsis
@pytest.mark.parametrize(
    ("step", "app", "ready"),
    [
        ("extracao", "1.0.0", True),
        ("conferencia", "1.0.0", True),
        ("antes-da-troca", "1.0.0", True),
        ("entre-as-trocas", None, False),
        ("depois-da-troca", "1.1.0", False),
        ("antes-dos-atalhos", "1.1.0", True),
    ],
)
def test_crash_in_each_step_is_repaired_by_the_next_run(setups, computer, step, app, ready):
    assert computer.install(setups("1.0.0")) == 0
    before = tree(computer.app)
    assert computer.install(setups("1.1.0"), FEATHERBOX_TESTE_QUEDA=step) == 99
    if app is None:  # o limite aceito: só a anterior, inteira
        assert not computer.app.exists() and tree(computer.root / "anterior") == before
        # Mesmo recusando a versão nova, a anterior volta.
        assert computer.install(setups("1.2.0", "1")) == 6
        assert tree(computer.app) == before and computer.version() == "1.0.0"
        assert not computer.leftovers()
    else:
        expected = before if app == "1.0.0" else tree(setups(app).parent / "pacote")
        assert tree(computer.app) == expected
        if ready:
            assert computer.version() == app
    assert computer.install(setups("1.1.0")) == 0
    assert computer.version() == "1.1.0" and computer.leftovers() == {"anterior"}
    assert computer.uninstall() == 0 and not computer.root.exists()


@needs_nsis
def test_two_setups_do_not_run_together(setups, computer):
    assert computer.install(setups("1.0.0")) == 0
    with computer.start(computer.command(setups("1.2.0", "trava"))) as first:
        end = time.monotonic() + 30
        while not (computer.root / "nova" / "codigo.txt").exists():
            assert time.monotonic() < end
            time.sleep(0.05)
        assert computer.install(setups("1.1.0")) == 2
        assert first.alive() and (computer.root / "nova").exists()
    assert computer.version() == "1.0.0"


# -- pastas que levam a outro lugar -----------------------------------------------------------
def junction(link: Path, target: Path) -> None:
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        check=True,
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


@needs_nsis
@pytest.mark.parametrize("name", ["", "app", "nova", "anterior"])
def test_junction_is_refused(setups, computer, name):
    assert computer.install(setups("1.0.0")) == 0
    target = computer.home / "alvo"
    link = computer.root / name if name else computer.root
    if link.exists():
        link.rename(target)
    else:
        target.mkdir()
        (target / "foto.jpg").write_bytes(b"do usuario")
    before = tree(target)
    junction(link, target)
    try:
        assert computer.install(setups("1.1.0"), "/PASSIVO") == 2
        assert computer.uninstall() == 2
        assert tree(target) == before
    finally:
        link.rmdir()


@needs_nsis
def test_junction_deep_inside_does_not_take_its_target_along(setups, computer):
    assert computer.install(setups("1.0.0")) == 0
    target = computer.home / "alvo"
    target.mkdir()
    (target / "foto.jpg").write_bytes(b"do usuario")
    junction(computer.app / "_internal" / "ligada", target)
    assert computer.install(setups("1.1.0")) == 0  # vai junto para "anterior"
    junction(computer.app / "ligada", target)
    assert computer.install(setups("1.2.0")) == 0  # apaga a primeira "anterior"
    assert computer.uninstall() == 0
    assert (target / "foto.jpg").read_bytes() == b"do usuario"
    assert not computer.root.exists()
