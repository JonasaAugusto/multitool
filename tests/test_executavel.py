"""scripts/executavel.py com programas pequenos em Python: nada aparece na tela de quem testa."""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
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
