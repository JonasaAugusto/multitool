import json

import httpx
import pytest

from .. import cli, logic
from .test_logic import respond

NETWORK = httpx.MockTransport(respond)


@pytest.fixture
def waits(monkeypatch):
    """Troca a espera entre verificações por um registro."""
    found = []
    original = logic.monitor

    async def sleep(seconds):
        found.append(seconds)

    monkeypatch.setattr(
        logic, "monitor", lambda *args, **options: original(*args, **options, sleep=sleep)
    )
    return found


def test_everything_up(waits, capsys):
    assert cli.main(["ok.test", "https://ok.test"], NETWORK) == 0
    out, err = capsys.readouterr()
    assert (
        len(out.splitlines()) == 1 and err == "" and waits == []
    )  # endereço repetido conta uma vez
    assert "no ar  https://ok.test  HTTP 200" in out


@pytest.mark.parametrize("host,detail", [("erro.test", "HTTP 503"), ("fora.test", "Sem resposta")])
def test_one_failure_is_code_1(capsys, host, detail):
    assert cli.main(["ok.test", host], NETWORK) == 1
    out, err = capsys.readouterr()
    assert f"FALHA  https://{host}  {detail}" in out and "no ar  https://ok.test" in out
    assert err == ""


def test_repeats_as_json_lines(waits, capsys):
    args = ["ok.test", "fora.test", "--vezes", "3", "--intervalo", "30", "--json"]
    assert cli.main(args, NETWORK) == 1
    out, err = capsys.readouterr()
    records = [json.loads(line) for line in out.splitlines()]
    assert len(records) == 6 and waits == [30, 30]
    assert records[0]["endereco"] == "https://ok.test"
    assert records[0]["no_ar"] is True and records[0]["status"] == 200
    assert records[1]["no_ar"] is False and records[1]["latencia_ms"] is None
    assert "100% de 3  https://ok.test" in err and "0% de 3  https://fora.test" in err


def test_a_failure_in_the_middle_is_not_forgotten(waits):
    answers = iter([200, 500, 200])
    network = httpx.MockTransport(lambda request: httpx.Response(next(answers)))
    assert cli.main(["ok.test", "--vezes", "3"], network) == 1
    assert waits == [600, 600]


def test_output_file(tmp_path, capsys):
    target = tmp_path / "ping.txt"
    assert cli.main(["ok.test", "--saida", str(target)], NETWORK) == 0
    assert "https://ok.test" in target.read_text("utf-8")
    assert capsys.readouterr().out == ""

    def refuse(request):
        raise AssertionError("não podia usar a rede")

    before = target.read_bytes()
    assert cli.main(["ok.test", "--saida", str(target)], httpx.MockTransport(refuse)) == 1
    assert target.read_bytes() == before and "--substituir" in capsys.readouterr().err
    assert cli.main(["ok.test", "--saida", str(target), "--substituir"], NETWORK) == 0


def test_bad_address(capsys):
    assert cli.main(["ftp://x.test"], NETWORK) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("Erro: ") and "http" in err


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["ok.test", "--vezes", "0"],
        ["ok.test", "--intervalo", "1"],
        ["ok.test", "--intervalo", "nan"],
        ["ok.test", "--intervalo", "inf"],
    ],
)
def test_wrong_usage(args):
    with pytest.raises(SystemExit) as stop:
        cli.main(args, NETWORK)
    assert stop.value.code == 2


def test_help(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--help"])
    assert stop.value.code == 0 and "--intervalo" in capsys.readouterr().out
