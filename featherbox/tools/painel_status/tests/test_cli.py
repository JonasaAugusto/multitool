import io
import json
import sys

import httpx
import pytest

from .. import cli
from .test_logic import respond

NETWORK = httpx.MockTransport(respond)


def test_everything_up(capsys):
    assert cli.main(["API | ok.test/saude", "http://ok.test"], NETWORK) == 0
    out, err = capsys.readouterr()
    first, second = out.splitlines()
    assert first.startswith("no ar  API — https://ok.test/saude  HTTP 200")
    assert second.startswith("no ar  http://ok.test  HTTP 200") and err == "● No ar\n"


@pytest.mark.parametrize(
    "host,detail",
    [("erro.test", "HTTP 503"), ("fora.test", "Sem resposta"), ("lento.test", "Tempo esgotado")],
)
def test_one_failure_is_code_1(host, detail, capsys):
    assert cli.main(["ok.test", host], NETWORK) == 1
    out, err = capsys.readouterr()
    assert f"FALHA  https://{host}  {detail}" in out and "Parcial: 1 de 2" in err


def test_list_from_file_as_json(tmp_path, capsys):
    source = tmp_path / "lista.txt"
    lines = ["Início | ok.test", "", *(f"h{i}.test" for i in range(25))]
    source.write_text("\n".join(lines), "utf-8-sig")
    assert cli.main(["--arquivo", str(source), "--json"], NETWORK) == 1
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(records) == 26
    assert records[0]["rotulo"] == "Início" and records[0]["endereco"] == "https://ok.test"
    assert records[0]["no_ar"] is True and records[1]["status"] == 503


def test_local_addresses_from_standard_input(monkeypatch, capsys):
    def up(request):
        return httpx.Response(200)

    data = io.BytesIO(b"Local | http://127.0.0.1:8000\n")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(data))
    assert cli.main(["--arquivo", "-"], httpx.MockTransport(up)) == 0
    assert "Local — http://127.0.0.1:8000" in capsys.readouterr().out


def test_output_file(tmp_path, capsys):
    target = tmp_path / "situacao.txt"
    target.write_text("meu")
    requests = []

    def count(request):
        requests.append(request)
        return httpx.Response(200)

    args = ["ok.test", "--saida", str(target)]
    assert cli.main(args, httpx.MockTransport(count)) == 1
    assert target.read_text() == "meu" and requests == []
    assert "--substituir" in capsys.readouterr().err
    assert cli.main([*args, "--substituir"], NETWORK) == 0
    assert "no ar" in target.read_text("utf-8") and capsys.readouterr().out == ""


def test_input_and_usage_errors(tmp_path, capsys):
    for args in (["ftp://ok.test"], ["ok.test", "ok.test"], ["--arquivo", str(tmp_path / "nada")]):
        assert cli.main(args, NETWORK) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("Erro: ")
    for args in ([], ["ok.test", "--arquivo", "lista.txt"]):
        with pytest.raises(SystemExit) as stop:
            cli.main(args, NETWORK)
        assert stop.value.code == 2
