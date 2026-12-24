"""Linha de comando, sem modelo de verdade, sem rede e sem as pastas do usuário."""

import io
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from featherbox_kit import cli_ai, media
from featherbox_kit.ai import AIConnectionError, ChatResult, Usage

from .. import audio, cli, transcript
from . import test_audio as fakes
from .test_audio import models, recording, source  # noqa: F401  (fixtures)

PACKAGE = cli.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
TRANSCRIBE = audio.transcribe
VTT = """WEBVTT

00:00:01.500 --> 00:00:03.000
<v Ana>Bom dia.

00:01:00.000 --> 00:01:02.000
Ação.
"""
EDITABLE = "[00:00:00] Bom dia.\n[00:00:04] Vamos começar.\n[00:00:12] Primeiro item.\n"
ONLY = "--so-transcricao"


def use(monkeypatch, target):
    def transcribe(*args, **options):
        return TRANSCRIBE(*args, **options, target=target)

    monkeypatch.setattr(cli.audio, "transcribe", transcribe)


@pytest.fixture
def machine(models, recording, source, monkeypatch):  # noqa: F811
    """Computador com o modelo comum e uma gravação que rende três falas."""
    use(monkeypatch, fakes.talking)
    return str(source)


@pytest.fixture
def without_model(machine, models):  # noqa: F811
    folder = models.parent / "transcricao" / "large-v3"
    (folder / "model.bin").unlink()
    return folder


def test_help_is_light_and_app_free():
    code = (
        "import sys, importlib\n"
        f"cli = importlib.import_module({cli.__name__!r})\n"
        "try:\n    cli.main(['--help'])\nexcept SystemExit as end:\n    assert end.code == 0\n"
        "heavy = ('numpy', 'ctranslate2', 'tokenizers', 'httpx', 'PySide6', 'featherbox.core')\n"
        "sys.exit(str([m for m in heavy if m in sys.modules] or '') or 0)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "--so-transcricao" in done.stdout.decode()


def test_ready_transcript_needs_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.audio, "transcribe", lambda *a, **k: pytest.fail("não é gravação"))
    file = tmp_path / "reunião.vtt"
    file.write_text(VTT, "utf-8")
    assert cli.main([str(file), ONLY]) == 0
    out = capsys.readouterr().out
    assert out == "[00:00:01 | Ana] Bom dia.\n[00:01:00] Ação.\n"
    assert [line.text for line in transcript.from_editable(out).lines] == ["Bom dia.", "Ação."]


def test_warnings_go_to_stderr(tmp_path, capsys):
    file = tmp_path / "a.vtt"
    file.write_text(VTT.replace("WEBVTT\n", "WEBVTT\n\nNOTE nada\n"), "utf-8")
    assert cli.main([str(file), ONLY]) == 0
    out, err = capsys.readouterr()
    assert "Aviso: Comentários" in err and "Aviso" not in out


def test_bad_text_file(tmp_path, capsys):
    file = tmp_path / "a.txt"
    file.write_bytes(b"\x00\x01" * 50)
    assert cli.main([str(file), ONLY]) == 1
    assert "não parece ser texto" in capsys.readouterr().err


def test_recording_goes_to_stdout_with_progress(machine, capsys):
    assert cli.main([machine, ONLY]) == 0
    out, err = capsys.readouterr()
    assert out == EDITABLE and "Conferindo" in err


def test_saves_and_protects_files(machine, tmp_path, capsys):
    target = tmp_path / "ata.txt"
    assert cli.main([machine, ONLY, "--saida", str(target)]) == 0
    assert target.read_text("utf-8") == EDITABLE and capsys.readouterr().out == ""
    target.write_text("meu", "utf-8")
    assert cli.main([machine, ONLY, "--saida", str(target)]) == 1
    assert "--substituir" in capsys.readouterr().err and target.read_text("utf-8") == "meu"
    assert cli.main([machine, ONLY, "--saida", machine, "--substituir"]) == 1
    assert Path(machine).read_bytes() == b"x"


def test_text_is_not_lost_if_saving_fails(machine, tmp_path, monkeypatch, capsys):
    def full(*args):
        raise OSError(28, "disco cheio")

    monkeypatch.setattr(cli.cli, "write_output", full)
    assert cli.main([machine, ONLY, "--saida", str(tmp_path / "a.txt")]) == 1
    out, err = capsys.readouterr()
    assert out == EDITABLE and "disco cheio" in err


def test_incomplete_is_saved_and_fails(
    machine,
    recording,  # noqa: F811
    tmp_path,
    monkeypatch,
    capsys,
):
    recording(duration=3600.0)
    use(monkeypatch, fakes.fails_after_forty)
    target = tmp_path / "parcial.txt"
    assert cli.main([machine, ONLY, "--saida", str(target)]) == 1
    rows = target.read_text("utf-8").splitlines()
    assert rows[0].startswith("# Aviso: Transcrição incompleta: vai só até 00:06:39")
    assert rows[1] == "" and len(rows) == 42
    assert "Transcrição incompleta: vai só até 00:06:39 de 01:00:00" in capsys.readouterr().err


@pytest.mark.parametrize("target", [fakes.sleeps_after_forty, fakes.sleeps])
def test_ctrl_c_keeps_what_was_done(machine, monkeypatch, capsys, target):
    expected = 40 if target is fakes.sleeps_after_forty else 0

    def transcribe(*args, status, **options):
        def watch():
            pause = threading.Event()
            while status.stage != "Transcrevendo…" or len(status.segments) < expected:
                pause.wait(0.05)
            status.stage = "Pronto para interromper"

        threading.Thread(target=watch, daemon=True).start()
        return TRANSCRIBE(*args, status=status, **options, target=target)

    def interrupted(text, **options):
        if "interromper" in text:
            assert fakes.multiprocessing.active_children()
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.audio, "transcribe", transcribe)
    monkeypatch.setattr(cli.cli, "print", interrupted, raising=False)
    assert cli.main([machine, ONLY]) == 1
    out, err = capsys.readouterr()
    assert not fakes.multiprocessing.active_children()
    assert out.count("Fala ") == expected
    assert ("incompleta" in err) is ("incompleta" in out) is bool(expected)


def test_without_model_nothing_is_downloaded(machine, without_model, monkeypatch, capsys):
    monkeypatch.setattr(cli.model, "download", lambda *a: pytest.fail("baixou sem pedir"))
    assert cli.main([machine, ONLY]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    for text in ("5 B", "MIT", "--baixar-modelo"):
        assert text in err


def test_downloads_only_when_asked(machine, without_model, monkeypatch, capsys):
    calls = []

    def download(folder, progress, cancel):
        calls.append(folder)
        (folder / "model.bin").write_bytes(b"xxx")

    monkeypatch.setattr(cli.model, "download", download)
    models_dir = ["--modelos", str(without_model.parent.parent / "ata_reuniao")]
    assert cli.main([machine, ONLY, "--baixar-modelo", *models_dir]) == 0
    out, err = capsys.readouterr()
    assert calls == [without_model] and out == EDITABLE and cli.model.REPOSITORY in err
    assert cli.main(["--baixar-modelo"]) == 0  # sem --modelos, acha a pasta comum
    assert len(calls) == 1 and "já está" in capsys.readouterr().err


def test_bad_recording_is_refused_before_the_download(
    machine,
    without_model,
    recording,  # noqa: F811
    monkeypatch,
    capsys,
):
    recording(kinds=("video",))
    monkeypatch.setattr(cli.model, "download", lambda *a: pytest.fail("baixou à toa"))
    assert cli.main([machine, ONLY, "--baixar-modelo"]) == 1
    assert "faixa de áudio" in capsys.readouterr().err


def test_missing_file_or_ffmpeg(machine, tmp_path, monkeypatch, capsys):
    assert cli.main([str(tmp_path / "nada.mp3"), ONLY]) == 1
    assert "não existe" in capsys.readouterr().err
    monkeypatch.setattr(media, "find_tools", fakes.FIND_TOOLS)
    monkeypatch.setattr(media, "find_program", lambda name: None)
    assert cli.main([machine, ONLY]) == 1
    assert media.INSTALL_FFMPEG in capsys.readouterr().err


def test_wrong_use(machine):
    wrong = (
        [],
        [machine, ONLY, "--idioma", "xx"],
        [machine, ONLY, "--revisado", "a.txt"],
        ["a.txt", "--revisado", "b.txt"],
        [machine, "--ver-envio"],
        ["a.txt", ONLY, "--ver-envio"],
        [machine, "--sim"],
        ["a.txt", ONLY, "--sim"],
    )
    for args in wrong:
        with pytest.raises(SystemExit) as stop:
            cli.main(args)
        assert stop.value.code == 2


# -- ata ---------------------------------------------------------------------------
MAIL = "ana.teste" + "@" + "exemplo.com"
TALK = f"[00:00:05] Fica decidido, vamos fechar com a Acme.\n[00:12:05] Avisem {MAIL} hoje.\n"
ITEM = {
    "tipo": "decisao",
    "texto": "Fechar com a Acme",
    "trecho": "vamos fechar com a Acme",
    "fala": 1,
}
ANSWER = {"resumo": "Fechamento.", "itens": [ITEM]}


class FakeAI:
    def __init__(self, *replies):
        self.replies = replies
        self.sent = []

    async def chat(self, messages, **options):
        self.sent.append(messages)
        reply = self.replies[min(len(self.sent), len(self.replies)) - 1]
        if isinstance(reply, BaseException):
            raise reply
        text = json.dumps(reply, ensure_ascii=False)
        return ChatResult(text, "deepseek-flash", "stop", Usage(100, 10, 110))


def ai_run(args, client):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*args, "--sim"], client)


@pytest.fixture
def talk(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    file = tmp_path / "conferida.txt"
    file.write_text(TALK, "utf-8")
    return file


@pytest.fixture
def long_talk(talk):
    row = "Falamos bastante sobre o contrato da Acme e do prazo dele. " * 3
    rows = [f"[{transcript.clock(n * 10)}] {n}x {row}" for n in range(500)]
    talk.write_text("\n".join(rows), "utf-8")
    return talk


def test_minutes_from_text(talk, capsys):
    client = FakeAI(ANSWER)
    assert ai_run([str(talk), "--uso"], client) == 0
    out, err = capsys.readouterr()
    assert "\\[00:00:05\\] Fechar com a Acme" in out and "“vamos fechar com a Acme”" in out
    assert "à DeepSeek" in err and "O áudio não é enviado" in err and "Tokens: entrada 100" in err
    assert len(client.sent) == 1 and MAIL not in str(client.sent)
    assert ai_run([str(talk), "--formato", "txt"], client) == 0
    assert "[00:00:05] Fechar com a Acme" in capsys.readouterr().out


def test_preview_sends_nothing_and_needs_no_key(talk, capsys):
    assert cli.main([str(talk), "--ver-envio"]) == 0
    out, err = capsys.readouterr()
    assert "#1 [00:00:05] Fica decidido" in out and "[[EMAIL-" in out and MAIL not in out
    assert "nada foi enviado" in err
    assert cli.main([str(talk), "--ver-envio", "--sem-mascara"]) == 0
    assert MAIL in capsys.readouterr().out
    assert cli.main([str(talk)]) == 1
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err


def test_help_tells_what_is_sent(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "O áudio nunca é enviado" in text and "transcrição são enviados à DeepSeek" in text


def test_recording_is_only_sent_after_review(machine, talk, monkeypatch, capsys):
    client = FakeAI(ANSWER)
    assert cli.main([machine], client) == 0
    out, err = capsys.readouterr()
    assert out == EDITABLE and "--revisado" in err and client.sent == []
    monkeypatch.setattr(cli.audio, "transcribe", lambda *a, **k: pytest.fail("transcreveu de novo"))
    assert ai_run([machine, "--revisado", str(talk)], client) == 0
    assert len(client.sent) == 1 and "Fechar com a Acme" in capsys.readouterr().out


def test_interrupted_minutes_are_marked_and_resumed(long_talk, tmp_path, capsys):
    target, progress = tmp_path / "ata.md", tmp_path / "andamento.json"
    args = [str(long_talk), "--saida", str(target), "--andamento", str(progress)]
    first = FakeAI(ANSWER, AIConnectionError("Sem rede."))
    assert ai_run(args, first) == 1
    assert "ATA INCOMPLETA: 1 de" in target.read_text("utf-8")
    assert "Sem rede." in capsys.readouterr().err
    second = FakeAI(ANSWER)
    assert ai_run([*args, "--substituir"], second) == 0
    paid = [m[-1]["content"].count("#") for m in (*first.sent[:1], *second.sent)]
    assert "INCOMPLETA" not in target.read_text("utf-8")
    third = FakeAI(ANSWER)
    assert ai_run([*args, "--substituir"], third) == 0  # nem precisa de chave
    assert third.sent == [] and len(paid) >= 3
    assert not list(tmp_path.glob("*.part*"))


def test_ctrl_c_delivers_what_was_paid(long_talk, capsys):
    assert ai_run([str(long_talk)], FakeAI(ANSWER, KeyboardInterrupt())) == 1
    out, err = capsys.readouterr()
    assert "ATA INCOMPLETA: 1 de" in out and "Cancelado" in err
    assert ai_run([str(long_talk)], FakeAI(KeyboardInterrupt())) == 1
    assert capsys.readouterr().out == ""


def test_nothing_received_writes_no_minutes(talk, tmp_path, capsys):
    target = tmp_path / "ata.md"
    assert ai_run([str(talk), "--saida", str(target)], FakeAI(AIConnectionError("Sem rede."))) == 1
    assert not target.exists() and "Sem rede." in capsys.readouterr().err


def test_conflicting_paths_stop_before_paying(talk, tmp_path, capsys):
    client = FakeAI(ANSWER)
    other = tmp_path / "ata.md"
    for extra in (
        ["--saida", talk],
        ["--andamento", talk],
        ["--saida", other, "--andamento", other],
        ["--andamento", tmp_path / "nada" / "a.json"],
    ):
        assert ai_run([str(talk), *map(str, extra)], client) == 1
    other.write_text("meu", "utf-8")
    assert ai_run([str(talk), "--saida", str(other)], client) == 1
    assert ai_run([str(talk), "--andamento", str(other)], client) == 1
    assert client.sent == [] and other.read_text("utf-8") == "meu"
    assert talk.read_text("utf-8") == TALK


def test_people_are_only_named_with_confirmation(talk, capsys):
    talk.write_text("Ana: eu mando o contrato amanhã.\nBia: ok.\nAna: certo.\nBia: sim.\n", "utf-8")
    raw = {"tipo": "tarefa", "texto": "Mandar", "responsavel": "Ana", "fala": 1}
    client = FakeAI({"resumo": "x", "itens": [raw | {"trecho": "eu mando o contrato amanhã"}]})
    assert ai_run([str(talk), "--formato", "txt"], client) == 0
    out, err = capsys.readouterr()
    assert "Responsável: não identificado" in out and "--confirmar-pessoas" in err
    assert ai_run([str(talk), "--formato", "txt", "--confirmar-pessoas"], client) == 0
    assert "Responsável: Ana" in capsys.readouterr().out


def test_minutes_of_a_cut_transcript_say_so(tmp_path, capsys):
    cut_file = tmp_path / "cortada.txt"
    cut_file.write_text(f"# Aviso: Transcrição incompleta: vai só até 00:12:05.\n\n{TALK}", "utf-8")
    ai = FakeAI({"resumo": "Contrato.", "itens": []})
    assert ai_run([str(cut_file)], ai) == 0
    out, err = capsys.readouterr()
    assert "Transcrição incompleta" in out.replace("\\", "") and "incompleta" in err
    assert "Transcrição incompleta" not in json.dumps(ai.sent[0], ensure_ascii=False)
    assert cli.main([str(cut_file), ONLY]) == 0  # e continua no texto entregue
    assert capsys.readouterr().out.startswith("# Aviso: Transcrição incompleta")


@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(long_talk, tmp_path, monkeypatch, capsys, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    client, progress = FakeAI(ANSWER), tmp_path / "andamento.json"
    args = [str(long_talk), "--andamento", str(progress)]
    assert cli.main(args, client) == (0 if sent else 1)
    out, err = capsys.readouterr()
    assert bool(client.sent) == bool(out) == progress.exists() == sent
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu, em todas as partes
        assert len(client.sent) > 1
        assert all(message["content"] in err for request in client.sent for message in request)
