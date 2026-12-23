import json
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit.ocr.layout import Item

from .. import cli, logic
from .test_logic import PHRASE, draw

ROOT = Path(__file__).parents[cli.__name__.count(".") + 1]


def run_process(*args):
    return subprocess.run(
        [sys.executable, "-m", cli.__name__, *map(str, args)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd=ROOT,
        timeout=100,
    )


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "foto.png"
    path.write_bytes(b"conteudo")
    return path


@pytest.fixture
def reader(monkeypatch):
    """Troca a leitura por uma pronta e guarda como ela foi chamada."""
    calls = []

    def extract(sources, *, auto_rotate, on_status):
        calls.append((list(sources), auto_rotate))
        on_status(logic.Status("Lendo…"))
        items = [Item("Olá", 0.99, 0, 0, 40, 10), Item("mundo", 0.5, 0, 12, 60, 22)]
        return [logic.Document(s.name, [logic.Page(items)]) for s in sources]

    monkeypatch.setattr(logic, "extract", extract)
    return calls


def test_reads_real_images_and_skips_the_bad_one(tmp_path):
    draw(tmp_path / "ação.png", lines=(PHRASE,))
    (tmp_path / "ruim.jpg").write_bytes(b"nada")
    done = run_process(tmp_path / "ação.png", tmp_path / "ruim.jpg", tmp_path / "sumiu.png")
    out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
    assert done.returncode == 0, err
    assert "=== ação.png ===" in out and "manutenção" in out
    assert "Erro: ruim.jpg: imagem corrompida" in err and "Erro: sumiu.png" in err
    assert "Lendo ação.png" in err and "Lendo" not in out and "Traceback" not in err


def test_single_bad_file_fails_and_creates_nothing(tmp_path):
    (tmp_path / "ruim.jpg").write_bytes(b"nada")
    target = tmp_path / "texto.txt"
    done = run_process(tmp_path / "ruim.jpg", "--saida", target)
    message = done.stderr.decode("utf-8")
    assert done.returncode == 1 and done.stdout == b"" and not target.exists()
    assert "Erro: ruim.jpg: imagem corrompida" in message and "Traceback" not in message


def test_text_and_layout(image, reader, capsysbinary):
    assert cli.main([str(image)]) == 0
    out, err = capsysbinary.readouterr()
    assert out.decode() == "Olá\nmundo\n"
    assert "Lendo…" in err.decode() and "1 trecho(s) com baixa confiança" in err.decode()
    assert cli.main([str(image), "--disposicao", "paragrafos", "--sem-girar"]) == 0
    assert capsysbinary.readouterr().out.decode() == "Olá mundo\n"
    assert reader == [([image], True), ([image], False)]


def test_json_by_option_or_extension(image, reader, tmp_path, capsysbinary):
    assert cli.main([str(image), "--formato", "json"]) == 0
    data = json.loads(capsysbinary.readouterr().out)
    assert data[0]["arquivo"] == "foto.png" and data[0]["paginas"][0]["texto"] == "Olá\nmundo"
    target = tmp_path / "saida.JSON"
    assert cli.main([str(image), "--saida", str(target)]) == 0
    assert json.loads(target.read_text("utf-8")) == data


def test_results_keep_the_order_of_the_files(image, reader, tmp_path, capsys):
    other = tmp_path / "b.png"
    other.write_bytes(b"x")
    args = [str(tmp_path / "a.pdf"), str(image), str(tmp_path / "nao.png"), str(other)]
    assert cli.main([*args, "--formato", "json", "--saida", str(tmp_path / "r.json")]) == 0
    data = json.loads((tmp_path / "r.json").read_text("utf-8"))
    assert [d["arquivo"] for d in data] == ["a.pdf", "foto.png", "nao.png", "b.png"]
    assert [bool(d["erro"]) for d in data] == [True, False, True, False]
    assert capsys.readouterr().err.count("Erro: ") == 2


def test_no_readable_file(tmp_path, reader, capsys):
    assert cli.main([str(tmp_path / "a.png"), str(tmp_path / "b.png")]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.count("não existe") == 2 and reader == []


def test_general_failure_of_a_batch(image, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise logic.OcrError("Modelos de OCR ausentes")

    monkeypatch.setattr(logic, "extract", broken)
    assert cli.main([str(image), str(image)]) == 1
    assert "Erro: Modelos de OCR ausentes" in capsys.readouterr().err


def test_image_without_text(image, monkeypatch, capsys):
    monkeypatch.setattr(logic, "extract", lambda *a, **k: [logic.Document("foto.png")])
    assert cli.main([str(image)]) == 0
    out, err = capsys.readouterr()
    assert out == "" and "Nenhum texto" in err


def test_existing_output_is_refused_before_reading(image, reader, tmp_path, capsys):
    target = tmp_path / "texto.txt"
    target.write_text("meu")
    assert cli.main([str(image), "--saida", str(target)]) == 1
    assert target.read_text() == "meu" and reader == []
    assert "--substituir" in capsys.readouterr().err
    assert cli.main([str(image), "--saida", str(target), "--substituir"]) == 0
    assert target.read_text("utf-8") == "Olá\nmundo\n"


@pytest.mark.parametrize("args", [[], ["a.png", "--formato", "pdf"]])
def test_wrong_usage(args):
    with pytest.raises(SystemExit) as stop:
        cli.main(args)
    assert stop.value.code == 2
