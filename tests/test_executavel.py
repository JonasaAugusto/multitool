"""scripts/executavel.py com programas pequenos em Python: nada aparece na tela de quem testa."""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if sys.platform != "win32":
    pytest.skip("áreas de trabalho do Windows", allow_module_level=True)

spec = importlib.util.spec_from_file_location("executavel", ROOT / "scripts" / "executavel.py")
executavel = sys.modules["executavel"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(executavel)

# O Python da instalação: o do ambiente virtual só abre outro processo, e o sem "w" tem console.
PYTHON = str(Path(sys._base_executable).with_name("pythonw.exe"))

WINDOW = """\
import ctypes, json, os, subprocess, sys, time
from ctypes import wintypes
from pathlib import Path

user = ctypes.WinDLL("user32", use_last_error=True)
user.CreateWindowExW.restype = wintypes.HWND
user.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

def window(title, name="STATIC"):
    return user.CreateWindowExW(
        0, name, title, 0x10CF0000, 50, 50, 300, 200, None, None, None, None
    )

def pump(seconds):
    message, end = wintypes.MSG(), time.monotonic() + seconds
    while time.monotonic() < end:
        while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user.DispatchMessageW(ctypes.byref(message))
        time.sleep(0.01)

def child(code, *args):
    return subprocess.Popen([sys.executable, "-c", code, *args])

HERE = Path(__file__).parent
"""


@pytest.fixture
def program(tmp_path):
    """Grava um programa que já sabe abrir janelas; devolve o comando."""

    def write(body: str, name: str = "programa.py") -> list[str]:
        file = tmp_path / "programa" / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(WINDOW + body, "utf-8")
        return [PYTHON, str(file)]

    return write


@pytest.fixture
def env(tmp_path):
    return executavel.isolated_environment(tmp_path / "isolado")


def wait_for(condition, seconds: float = 20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := condition():
            return result
        time.sleep(0.02)
    raise AssertionError("não aconteceu a tempo")


def is_running(pid: int) -> bool:
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) != 0
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


# -- abrir isolado -------------------------------------------------------------
def test_window_opens_only_on_the_separate_desktop(program, env, tmp_path):
    command = program("window('Só na outra área'); pump(30)")
    current = executavel.current_desktop()
    with executavel.opened(command, env, tmp_path) as running:
        found = wait_for(lambda: executavel.visible_windows(running.desktop))
        assert {pid for _, pid in found} == {running.pid}
        for _ in range(20):
            assert running.pid not in {pid for _, pid in executavel.visible_windows(current)}
            front = ctypes.windll.user32.GetForegroundWindow()
            assert front not in {window for window, _ in found}
            time.sleep(0.02)
    assert not is_running(running.pid)


def test_children_end_with_the_program_and_only_them(program, env, tmp_path):
    command = program("child('import time; time.sleep(60)'); pump(60)")
    with executavel.opened(command, env, tmp_path) as running:
        pids = wait_for(lambda: len(running.pids()) == 2 and running.pids())
        assert os.getpid() not in pids
    wait_for(lambda: not any(is_running(pid) for pid in pids), 5)


def test_group_cannot_use_the_clipboard_nor_switch_desktops(program, env, tmp_path):
    # Pergunta ao Windows pelos limites: tentar de verdade mexeria no que o usuário copiou.
    with executavel.opened(program("pump(30)"), env, tmp_path) as running:
        limits = ctypes.c_uint32()
        kernel = ctypes.WinDLL("kernel32")
        job = ctypes.c_void_p(running.job)
        assert kernel.QueryInformationJobObject(job, 4, ctypes.byref(limits), 4, None)
    assert limits.value & 0x46 == 0x46  # ler, gravar e trocar de área


def test_environment_has_no_keys_and_no_real_folder(program, tmp_path, monkeypatch):
    secrets = {
        "DEEPSEEK_API_KEY": "inventada",
        "DEEPSEEK_BASE_URL": "x",
        "GOOGLE_CLIENT_ID": "x",
        "MEU_TOKEN": "x",
        "db_password": "x",
        "QT_QPA_PLATFORM": "offscreen",
        "PYTHONPATH": "x",
        "HF_HUB_CACHE": "x",
        "FEATHERBOX_TESTE_YOUTUBE": "x",
    }
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)
    folder = tmp_path / "isolado"
    env = executavel.isolated_environment(folder, {"FEATHERBOX_TESTE_MODELOS": "ação"})
    command = program(
        "(HERE / 'ambiente.json').write_text(json.dumps(dict(os.environ)), 'utf-8')\n"
    )
    with executavel.opened(command, env, tmp_path) as running:
        wait_for(lambda: not running.alive())
        assert running.exit_code() == 0
    seen = json.loads((Path(command[1]).parent / "ambiente.json").read_text("utf-8"))
    assert not {name.upper() for name in secrets} & seen.keys()
    assert seen["FEATHERBOX_TESTE_MODELOS"] == "ação"
    for name in ("FEATHERBOX_DATA_DIR", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HF_HOME"):
        assert Path(seen[name]).is_relative_to(folder), name


@pytest.mark.parametrize("place", ["Featherbox", "Featherbox/dentro", "."])
def test_real_data_folder_is_refused_before_opening(program, env, tmp_path, monkeypatch, place):
    local = tmp_path / "local-inventado"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    command = program("(HERE / 'abriu').touch()")
    env["FEATHERBOX_DATA_DIR"] = str(local / place)
    with pytest.raises(executavel.RunError, match="dados do usuário"):
        with executavel.opened(command, env, tmp_path):
            pass
    assert not (Path(command[1]).parent / "abriu").exists()


def test_real_data_folder_is_refused_even_if_localappdata_was_changed(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    # Só monta o caminho: nada é lido nem criado ali.
    real = Path.home() / "AppData" / "Local" / "Featherbox"
    with pytest.raises(executavel.RunError, match="dados do usuário"):
        executavel.refuse_real_data(real)


def test_missing_data_folder_is_refused(program, env, tmp_path):
    del env["FEATHERBOX_DATA_DIR"]
    with pytest.raises(executavel.RunError, match="pasta de dados"):
        with executavel.opened(program(""), env, tmp_path):
            pass


def test_env_file_beside_the_program_is_refused(program, env, tmp_path):
    command = program("(HERE / 'abriu').touch()")
    (Path(command[1]).parent / ".env").touch()  # vazio, inventado aqui
    with pytest.raises(executavel.RunError, match=r"\.env"):
        with executavel.opened(command, env, tmp_path):
            pass
    assert not (Path(command[1]).parent / "abriu").exists()


# -- vigia ---------------------------------------------------------------------
def watched(command, env, cwd, limit: float = 30.0, grace: float = 10.0):
    with executavel.opened(command, env, cwd) as running:
        watcher = executavel.Watcher(running)
        watcher.follow(limit, grace)
    return watcher


def test_single_window_is_approved(program, env, tmp_path):
    watcher = watched(program("window('Principal'); pump(0.5)"), env, tmp_path)
    assert watcher.problems() == []
    assert [window.title for window in watcher.windows.values()] == ["Principal"]
    report = watcher.report()
    assert report["processos"]["total"] == report["processos"]["maximo_ao_mesmo_tempo"] == 1
    assert report["processos"]["restantes"] == []


def test_child_that_opens_the_window_again_is_rejected(program, env, tmp_path):
    # Como um executável sem freeze_support: o processo filho abre o programa inteiro de novo.
    command = program(
        "window('Principal')\n"
        "again = None if sys.argv[1:] else subprocess.Popen([sys.executable, __file__, 'x'])\n"
        "pump(0.4 if sys.argv[1:] else 0.2)\n"
        "again and again.wait()\n"
    )
    watcher = watched(command, env, tmp_path)
    (problem,) = watcher.problems()
    assert "Janela 'Principal' aberta por outro processo: pythonw.exe" in problem
    assert str(watcher.running.pid) not in problem
    assert watcher.most == 2


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("ConsoleWindowClass", "Janela de console"), ("#32770", "Caixa de aviso do Windows")],
)
def test_console_and_warning_boxes_are_rejected(program, env, tmp_path, kind, expected):
    # Só a classe é imitada: um console de verdade poderia abrir o Terminal na tela do usuário.
    body = (
        "from ctypes import wintypes as w\n"
        "class Class(ctypes.Structure):\n"
        "    _fields_ = [('style', w.UINT), ('proc', ctypes.c_void_p), ('a', ctypes.c_int),\n"
        "        ('b', ctypes.c_int), ('instance', w.HANDLE), ('icon', w.HANDLE),\n"
        "        ('cursor', w.HANDLE), ('brush', w.HANDLE), ('menu', w.LPCWSTR),\n"
        "        ('name', w.LPCWSTR)]\n"
        f"kind = {kind!r}\n"
        "proc = ctypes.cast(user.DefWindowProcW, ctypes.c_void_p).value\n"
        "user.RegisterClassW(ctypes.byref(Class(proc=proc, name=kind)))\n"
        "assert window('Falha', kind)\n"
        "pump(0.4)\n"
    )
    watcher = watched(program(body), env, tmp_path)
    assert [window.kind for window in watcher.windows.values()] == [kind]
    (problem,) = watcher.problems()
    assert problem.startswith(expected)


def test_forgotten_child_is_rejected_and_ended(program, env, tmp_path):
    command = program("child('import time; time.sleep(60)'); pump(0.3)")
    watcher = watched(command, env, tmp_path, grace=0.5)
    (problem,) = watcher.problems()
    assert problem.startswith("Processo vivo depois do fim: pythonw.exe")
    (left,) = watcher.leftovers
    assert left["pid"] != watcher.running.pid
    wait_for(lambda: not is_running(left["pid"]), 5)


def test_child_that_leaves_in_time_is_not_a_leftover(program, env, tmp_path):
    watcher = watched(program("child('import time; time.sleep(1)')"), env, tmp_path)
    assert watcher.problems() == []
    assert watcher.report()["processos"]["total"] == 2


def test_stuck_program_is_ended_and_nothing_else(program, env, tmp_path):
    outside = subprocess.Popen([PYTHON, "-c", "import time; time.sleep(60)"])
    try:
        watcher = watched(program("child('input()'); pump(60)"), env, tmp_path, limit=1.0)
        assert watcher.problems() == ["O programa não terminou no prazo e foi encerrado."]
        wait_for(lambda: not any(is_running(pid) for pid in watcher.names), 5)
        assert outside.poll() is None
    finally:
        outside.kill()
        outside.wait()


def test_window_on_the_user_desktop_ends_the_program(program, env, tmp_path):
    # Nada abre na tela: a área separada é que se passa pela do usuário.
    with executavel.opened(program("window('x'); pump(30)"), env, tmp_path) as running:
        watcher = executavel.Watcher(running)
        watcher._current = running.desktop
        watcher.follow(20)
        assert not running.alive()
    (problem,) = watcher.problems()
    assert problem.endswith("abriu uma janela na tela do usuário e foi encerrado.")


def test_indicator_on_the_user_desktop_is_the_reason_for_ending(monkeypatch):
    ended = []
    running = executavel.Running(7, None, None, None, time.perf_counter())
    monkeypatch.setattr(executavel, "current_desktop", lambda: "usuário")
    monkeypatch.setattr(executavel, "visible_windows", lambda desktop: [])
    watcher = executavel.Watcher(running)
    monkeypatch.setattr(executavel.Running, "pids", lambda self: [7])
    monkeypatch.setattr(executavel.Running, "total", lambda self: 1)
    monkeypatch.setattr(executavel.Running, "end", lambda self: ended.append(True))
    monkeypatch.setattr(executavel, "_process_name", lambda pid: "programa.exe")
    monkeypatch.setattr(executavel, "_window_text", lambda *_: "UAC Input Indicator")
    monkeypatch.setattr(executavel, "visible_windows", lambda desktop: [(123, 7)])
    watcher.sample()
    assert ended
    (problem,) = watcher.problems()
    assert problem.endswith("abriu uma janela na tela do usuário e foi encerrado.")


# -- provar --------------------------------------------------------------------
@pytest.fixture
def as_program(monkeypatch):
    """O "executável" dos testes é um arquivo .py, aberto pelo Python sem console."""
    original = executavel._command
    monkeypatch.setattr(executavel, "_command", lambda exe: [PYTHON, *original(exe)])


REPORT = """\
assert sys.argv[1] == "--autoteste"
out = Path(sys.argv[2])
seen = {name: value for name, value in os.environ.items() if name.startswith("FEATHERBOX_TEST")}
def report(ok, **more):
    data = {"ok": ok, "variaveis": seen, "etapas": {"midia": {"ok": ok}}, **more}
    (out / "relatorio.json").write_text(json.dumps(data), "utf-8")
"""


def prove(command, tmp_path, *options):
    code = executavel.main(["provar", command[-1], "--saida", str(tmp_path / "prova"), *options])
    return code, json.loads((tmp_path / "prova" / "prova.json").read_text("utf-8"))


def test_prove_approves_and_passes_the_models(program, tmp_path, as_program, capsys):
    whisper = tmp_path / "modelos" / "large-v3"
    whisper.mkdir(parents=True)
    (whisper / "model.bin").touch()
    audio = tmp_path / "fala.wav"
    audio.touch()
    command = program(REPORT + "report(True); window('Principal'); pump(0.2)")
    code, proof = prove(command, tmp_path, "--modelos", str(whisper.parent), "--audio", str(audio))
    assert code == 0 and proof["aprovado"] and proof["problemas"] == []
    assert proof["codigo_de_saida"] == 0 and proof["autoteste"]["ok"]
    assert [window["titulo"] for window in proof["janelas"]] == ["Principal"]
    assert proof["autoteste"]["variaveis"] == {
        "FEATHERBOX_TESTE_MODELOS": str(whisper.parent),
        "FEATHERBOX_TEST_WHISPER_MODEL": str(whisper),
        "FEATHERBOX_TEST_WHISPER_AUDIO": str(audio),
    }
    assert capsys.readouterr().out.startswith("Aprovado")


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("report(False); sys.exit(1)", "O autoteste reprovou: midia."),
        ("report(True); sys.exit(3)", "O autoteste saiu com o código 3."),
        ("sys.exit(0)", "O autoteste não gravou o relatorio.json."),
        ("(out / 'relatorio.json').write_text('{')", "O relatorio.json do autoteste está ilegível"),
        ("report(True); child(REPEATED).wait()", "aberta por outro processo"),
        ("report(True); pump(60)", "não terminou no prazo"),
    ],
)
def test_prove_rejects(program, tmp_path, as_program, capsys, body, problem):
    repeated = WINDOW.replace("HERE = Path(__file__).parent\n", "") + "window('De novo'); pump(0.4)"
    old = tmp_path / "prova" / "autoteste" / "relatorio.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"ok": true}', "utf-8")  # sobra de uma prova anterior: não pode valer
    command = program(f"REPEATED = {repeated!r}\n{REPORT}{body}\n")
    code, proof = prove(command, tmp_path, "--limite", "2")
    assert code == 1 and not proof["aprovado"]
    assert len(proof["problemas"]) == 1 and problem in proof["problemas"][0]
    assert problem in capsys.readouterr().out


@pytest.mark.parametrize(
    ("alive", "on_user_desktop", "noted"),
    [(False, False, False), (True, False, True), (False, True, True)],
)
def test_only_a_window_already_closed_is_ignored(monkeypatch, alive, on_user_desktop, noted):
    watcher = executavel.Watcher(executavel.Running(7, None, None, None, time.perf_counter()))
    watcher.names[8] = "filho.exe"  # o indicador pertence a quem abriu a janela, até a um filho
    monkeypatch.setattr(executavel, "_window_text", lambda function, window: "")
    monkeypatch.setattr(executavel._user, "IsWindow", lambda window: alive)
    watcher._note(123, 8, on_user_desktop=on_user_desktop)
    assert bool(watcher.windows) is noted


def test_prove_refuses_real_folders_and_missing_files(program, tmp_path, as_program, monkeypatch):
    local = tmp_path / "local-inventado"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    command = program("(HERE / 'abriu').touch()")
    real, safe = str(local / "Featherbox"), str(tmp_path / "prova")
    (local / "Featherbox" / "models").mkdir(parents=True)
    for options in (
        [command[-1], "--saida", real],
        [command[-1], "--saida", safe, "--modelos", str(local / "Featherbox" / "models")],
        [command[-1], "--saida", safe, "--modelos", str(tmp_path / "nenhuma")],
        [command[-1], "--saida", safe, "--audio", str(tmp_path / "nenhum.wav")],
        [str(tmp_path / "nenhum.exe"), "--saida", safe],
    ):
        assert executavel.main(["provar", *options]) == 2, options
    assert not (Path(command[-1]).parent / "abriu").exists()
    assert not (local / "Featherbox" / "autoteste").exists()


# -- medir ---------------------------------------------------------------------
def measure(tmp_path, *options):
    output = tmp_path / "medidas"
    code = executavel.main(["medir", *options, "--saida", str(output), "--espera", "0.3"])
    return code, json.loads((output / "medidas.json").read_text("utf-8"))


def test_measure_compares_two_versions(program, tmp_path, as_program, capsys):
    # Cada abertura anota a pasta de dados que recebeu, para conferir a ordem e que são novas.
    body = (
        "assert len(sys.argv) == 1\n"
        "with open(HERE.parent / 'ordem.txt', 'a') as file:\n"
        "    print(Path(__file__).stem, os.environ['FEATHERBOX_DATA_DIR'], file=file)\n"
    )
    light = program(body + "window('Leve'); pump(30)", "leve.py")[1]
    heavy_body = "time.sleep(0.6); data = bytearray(b'x' * 60 * 2**20); window('Pesado'); pump(30)"
    heavy = program(body + heavy_body, "pesado.py")[1]
    code, result = measure(tmp_path, light, "--contra", heavy, "--rodadas", "2")
    assert code == 0 and result["problemas"] == []
    first, second = result["versoes"]
    assert first["rodadas_validas"] == second["rodadas_validas"] == 2
    assert first["rodada_descartada"] and len(first["abertura_s"]["valores"]) == 2
    assert second["abertura_s"]["minimo"] >= 0.6
    assert second["abertura_s"]["mediana"] > first["abertura_s"]["mediana"]
    for name in ("conjunto_de_trabalho_mb", "memoria_privada_mb"):
        assert 50 < second[name]["mediana"] - first[name]["mediana"] < 75, name
    folder = Path(light).parent
    assert first["arquivos"] == 2
    size = sum(file.stat().st_size for file in folder.iterdir())
    assert first["pasta_mb"] == round(size / 2**20, 1)
    lines = [line.split(maxsplit=1) for line in (tmp_path / "ordem.txt").read_text().splitlines()]
    assert [name for name, _ in lines] == ["leve", "pesado"] * 3
    assert len({data for _, data in lines}) == 6
    assert not any(Path(data).exists() for _, data in lines)
    shown = capsys.readouterr().out
    assert "| Abertura (s) |" in shown and "| Arquivos | 2 | 2 |" in shown


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("sys.exit(1)", "A janela principal não apareceu."),
        ("window('Rápida'); pump(0.1)", "O programa fechou antes da medida de memória."),
        ("window('Principal'); child(REPEATED); pump(30)", "aberta por outro processo"),
    ],
)
def test_measure_rejects(program, tmp_path, as_program, body, problem):
    repeated = WINDOW.replace("HERE = Path(__file__).parent\n", "") + "window('De novo'); pump(30)"
    command = program(f"REPEATED = {repeated!r}\n{body}\n")
    code, result = measure(tmp_path, command[-1], "--rodadas", "1")
    assert code == 1
    assert len(result["problemas"]) == 2  # também na rodada descartada
    assert all(problem in text for text in result["problemas"])


# -- abrir ---------------------------------------------------------------------
OPENED = """\
data = Path(os.environ["FEATHERBOX_DATA_DIR"])
def log(level):
    with open(data / "logs" / "app.log", "a", encoding="utf-8") as file:
        print(f"2026-12-24 10:00:00 | {level:<8} | teste - texto", file=file)
(data / "abriu").touch()
"""


def open_profile(command, tmp_path, data):
    output = tmp_path / "aberto"
    options = ["--dados", str(data), "--saida", str(output), "--espera", "0.3"]
    return executavel.main(["abrir", command[-1], *options]), output / "abrir.json"


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("log('INFO'); window('Principal'); pump(30)", None),
        ("log('ERROR'); window('Principal'); pump(30)", "Erro no registro"),
        ("window('Rápida'); pump(0.1)", "O programa fechou sozinho."),
        ("sys.exit(1)", "A janela principal não apareceu."),
    ],
)
def test_open_uses_the_given_profile(program, tmp_path, as_program, body, problem):
    data = tmp_path / "perfil"
    (data / "logs").mkdir(parents=True)
    old = "2026-12-23 10:00:00 | ERROR    | de outra vez\n"
    (data / "logs" / "app.log").write_text(old, "utf-8")
    code, file = open_profile(program(OPENED + body), tmp_path, data)
    found = json.loads(file.read_text("utf-8"))["problemas"]
    assert (data / "abriu").exists()
    assert code == bool(problem) and len(found) == bool(problem)
    assert not problem or problem in found[0]


def test_open_refuses_the_real_profile_and_a_missing_one(
    program, tmp_path, as_program, monkeypatch
):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-inventado"))
    real = tmp_path / "local-inventado" / "Featherbox"
    real.mkdir(parents=True)
    command = program(OPENED)
    for data in (real, real.parent, tmp_path / "nenhum"):
        assert open_profile(command, tmp_path, data)[0] == 2
    assert not list(real.iterdir())


def test_help_says_what_the_measure_does_not_show(capsys):
    with pytest.raises(SystemExit) as stop:
        executavel.main(["medir", "--help"])
    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "disco frio" in text and "já responde" in text
