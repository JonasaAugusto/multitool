import asyncio
import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from featherbox_kit import cli_ai
from featherbox_kit.ocr.layout import Item

from .. import cli, logic
from .test_improve import CPF, FakeAI, item, swap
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


# -- IA ------------------------------------------------------------------------
TEXT = f"Pagarnento da rnesa\nTotal 1.250,90\nPara Arnanda\nCPF {CPF}\n"
WRONG = (
    ("Pagarnento", "Pagamento"),
    ("rnesa", "mesa"),
    ("1.250,90", "1.260,90"),
    ("Arnanda", "Amanda"),
)


@pytest.fixture
def receipt(image, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    items = [Item(t, 0.99, 0, n * 20, 90, n * 20 + 12) for n, t in enumerate(TEXT.splitlines())]
    reads = []

    def extract(sources, *, auto_rotate, on_status):
        reads.append(sources)
        return [logic.Document(s.name, [logic.Page(items)]) for s in sources]

    monkeypatch.setattr(logic, "extract", extract)
    return str(image), reads


def ai_run(args, client):
    """Como num script, com --sim. A pergunta antes do envio tem um teste próprio, no fim."""
    return cli.main([*args, "--sim"], client)


def outputs(capsysbinary):
    return [part.decode("utf-8") for part in capsysbinary.readouterr()]


def test_correct_keeps_numbers_and_names_and_lists_them(receipt, capsysbinary):
    path, _ = receipt
    assert ai_run([path, "--corrigir", "--uso"], FakeAI(swap(*WRONG))) == 0
    out, err = outputs(capsysbinary)
    assert out == TEXT.replace("Pagarnento", "Pagamento").replace("rnesa", "mesa")
    assert "“1.250,90” → “1.260,90”: muda número" in err
    assert "“Arnanda” → “Amanda”: muda nome" in err
    assert "aplicadas: 2 de 4" in err and "total 15" in err


def test_accepting_numbers_or_everything(receipt, capsysbinary):
    path, _ = receipt
    assert ai_run([path, "--corrigir", "--aceitar-numeros"], FakeAI(swap(*WRONG))) == 0
    out, err = outputs(capsysbinary)
    assert "1.260,90" in out and "Arnanda" in out and "1.250,90" not in err
    assert ai_run([path, "--corrigir", "--aceitar-tudo"], FakeAI(swap(*WRONG))) == 0
    out, err = outputs(capsysbinary)
    assert "Amanda" in out and "ficou como estava" not in err


def test_corrected_json_has_the_original(receipt, capsysbinary):
    path, _ = receipt
    assert ai_run([path, "--corrigir", "--formato", "json"], FakeAI(swap(*WRONG))) == 0
    data = json.loads(outputs(capsysbinary)[0])
    assert "mesa" in data["texto_corrigido"]
    assert data["documentos"][0]["paginas"][0]["texto"] == TEXT.strip()


def test_preview_needs_no_key_and_shows_what_would_be_sent(receipt, capsysbinary):
    path, _ = receipt
    for option in ("--corrigir", "--estruturar"):
        refuse = FakeAI(AssertionError("não era para enviar"))
        assert cli.main([path, option, "--ver-envio"], refuse) == 0
        shown, err = outputs(capsysbinary)
        assert "nada foi enviado" in err and CPF not in shown and not refuse.calls
        reply = swap() if option == "--corrigir" else {"campos": [item("Total", "1.250,90")]}
        client = FakeAI(reply)
        assert ai_run([path, option], client) == 0
        outputs(capsysbinary)
        sent = client.calls[0][0][1]["content"]
        # Os códigos são sorteados a cada pedido; o resto é igual.
        random_codes = re.compile(r"(?<=-)[0-9a-f]{16}(?=>)|(?<=CPF-)[0-9a-f]+(?=-)")
        assert random_codes.sub("*", shown) == random_codes.sub("*", sent)
    assert cli.main([path, "--corrigir", "--ver-envio"]) == 0


def test_structure_in_json_and_csv(receipt, tmp_path, capsysbinary):
    path, _ = receipt
    fields = {"campos": [item("total", "1.250,90", "Total 1.250,90"), item("CNPJ", "11")]}
    assert ai_run([path, "--estruturar", "total, CNPJ"], FakeAI(fields)) == 0
    out, err = outputs(capsysbinary)
    states = [field["situacao"] for field in json.loads(out)["campos"]]
    assert states == ["está no texto", "não encontrado no texto"]
    assert "Aviso: Valores que não foram encontrados no texto: 1" in err
    target = tmp_path / "campos.csv"
    assert ai_run([path, "--estruturar", "--saida", str(target)], FakeAI(fields)) == 0
    rows = list(csv.reader(io.StringIO(target.read_text("utf-8-sig")), delimiter=";"))
    assert rows[1][:3] == ["total", "1.250,90", "está no texto"]


def test_without_a_key_it_fails_before_reading(receipt, capsysbinary):
    path, reads = receipt
    assert cli.main([path, "--corrigir"]) == 1
    out, err = outputs(capsysbinary)
    assert out == "" and "DEEPSEEK_API_KEY" in err and reads == []
    assert cli.main([path]) == 0  # sem IA, continua igual
    assert outputs(capsysbinary) == [TEXT, ""]


def test_interrupted_reply_is_a_failure(receipt, monkeypatch, tmp_path, capsysbinary):
    path, _ = receipt
    target = tmp_path / "novo.txt"
    args = [path, "--corrigir", "--saida", str(target)]
    assert ai_run(args, FakeAI(swap(*WRONG), reason="length")) == 1
    assert "cortada" in outputs(capsysbinary)[1] and not target.exists()
    monkeypatch.setattr(logic, "to_text", lambda *a: "a rnesa azul\n" * 1500)
    assert ai_run(args, FakeAI(swap(("rnesa", "mesa")), {"outro": 1})) == 1
    assert "incompleta" in outputs(capsysbinary)[1]
    assert "a mesa azul" in target.read_text("utf-8")  # o que foi pago não se perde


@pytest.mark.parametrize(
    "args",
    [
        ["--corrigir", "--estruturar"],
        ["--formato", "csv"],
        ["--estruturar", "--formato", "txt"],
        ["--aceitar-numeros"],
        ["--ver-envio"],
        ["--sem-mascara"],
        ["--sim"],
    ],
)
def test_ai_options_that_do_not_fit(args):
    with pytest.raises(SystemExit) as stop:
        cli.main(["a.png", *args])
    assert stop.value.code == 2


def test_partial_correction_says_so_in_the_output(receipt, monkeypatch, tmp_path, capsysbinary):
    path, _ = receipt
    monkeypatch.setattr(logic, "to_text", lambda *a: "a rnesa azul\n" * 1500)
    fix = swap(("rnesa", "mesa"))
    for fmt in ("txt", "json"):
        target = tmp_path / f"novo.{fmt}"
        args = [path, "--corrigir", "--formato", fmt, "--saida", str(target)]
        assert ai_run(args, FakeAI(fix, {"outro": 1})) == 1
        content = target.read_text("utf-8")
        if fmt == "txt":
            assert content.startswith("[Correção por IA incompleta. Sem corrigir: linhas ")
        else:
            assert "incompleta" in json.loads(content)["correcao_incompleta"]
    outputs(capsysbinary)
    assert ai_run([path, "--corrigir"], FakeAI(fix)) == 0
    assert "incompleta" not in "".join(outputs(capsysbinary))


def test_ctrl_c_keeps_what_was_paid(receipt, monkeypatch, tmp_path, capsysbinary):
    path, _ = receipt
    monkeypatch.setattr(logic, "to_text", lambda *a: "a rnesa azul\n" * 1500)
    real = asyncio.run

    def interrupted(work):
        real(work)
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.asyncio, "run", interrupted)
    target = tmp_path / "novo.txt"
    args = [path, "--corrigir", "--saida", str(target)]
    assert ai_run(args, FakeAI(swap(("rnesa", "mesa")), {"outro": 1})) == 1
    text = target.read_text("utf-8")
    assert text.startswith("[Correção por IA incompleta.") and "a mesa azul" in text
    assert "Cancelado" in outputs(capsysbinary)[1]


@pytest.mark.parametrize("option", ["--corrigir", "--estruturar"])
@pytest.mark.parametrize("typed,sent", [("s\n", True), ("\n", False), (None, False)])
def test_nothing_leaves_without_a_yes(receipt, monkeypatch, capsysbinary, option, typed, sent):
    """``None``: ninguém no terminal, como num script sem --sim."""
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: typed is not None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed or "s\n"))
    client = FakeAI(swap() if option == "--corrigir" else {"campos": [item("Total", "1.250,90")]})
    assert cli.main([receipt[0], option], client) == (0 if sent else 1)
    out, err = outputs(capsysbinary)
    assert len(client.calls) == sent and bool(out) == sent and CPF not in err
    assert ("[s/N]" in err) == (typed is not None) and ("nada foi enviado" in err) != sent
    if sent:  # o que foi mostrado é o que saiu
        assert all(message["content"] in err for message in client.calls[0][0])
