"""O grau, os textos fixos e a medida de acertos e alarmes falsos."""

import dataclasses
import json
import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from .. import links, logic
from ..findings import Finding

PACKAGE = logic.__name__.rpartition(".")[0]
ROOT = Path(__file__).parents[PACKAGE.count(".") + 2]
SAMPLES = json.loads((Path(__file__).parent / "amostras.json").read_text("utf-8"))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    links._extractor.cache_clear()
    links.split_domain.cache_clear()


@pytest.mark.parametrize(
    ("levels", "expected"),
    [
        ([], logic.NOTHING),
        ([1], logic.SOME),
        ([1, 1], logic.SOME),
        ([1, 1, 1], logic.SUSPECT),
        ([2], logic.SUSPECT),
        ([2, 2, 1, 1], logic.SUSPECT),
        ([2, 2, 2], logic.STRONG),
        ([3], logic.STRONG),
    ],
)
def test_verdict(levels, expected):
    assert logic.verdict([Finding(str(i), n, "", "") for i, n in enumerate(levels)]) == expected


def test_nothing_is_ever_called_safe():
    source = Path(logic.__file__).parent
    fixed = " ".join((*logic.VERDICTS, *map(logic.advice, logic.VERDICTS), logic.LIMITS))
    for name in ("logic", "links", "message", "findings", "cli"):
        file = source / f"{name}.py"
        fixed += file.read_text("utf-8") if file.exists() else ""
    denied = "Isso NÃO significa que é seguro: "  # a única frase em que a palavra pode aparecer
    assert logic.advice(logic.NOTHING).startswith(denied)
    fixed = fixed.replace(denied, "")
    assert not re.search(r"\b(?:segur[oa]s?|confi[aá]ve(?:l|is))\b", fixed, re.IGNORECASE)


def test_most_serious_first():
    levels = [item.level for item in logic.analyze_link("http://banco.com.br@1.1.1.1:81/").findings]
    assert levels == sorted(levels, reverse=True) and len(set(levels)) == 3


def test_result_has_no_control_characters():
    hostile = "\x1b[31m\x07\u202e\u200b\x9b"
    link = logic.analyze_link(f"http://a{hostile}.com/{hostile}")
    email = logic.analyze_email(
        f"From: {hostile}a <a{hostile}@b.com>\r\nSubject: {hostile}\r\n"
        f"Content-Type: text/html{hostile}; name={hostile}.exe\r\n\r\n"
        f"<a href='http://b.com/{hostile}'>www.a{hostile}.com</a>".encode()
    )
    for analysis in (link, email):
        texts = str(dataclasses.asdict(analysis))
        assert texts.isprintable() and "\\x" not in texts and "\\u" not in texts


def _missed(links_, wanted) -> list[tuple[str, str]]:
    graded = [(text, logic.analyze_link(text).verdict) for text in links_]
    return [item for item in graded if item[1] not in wanted]


ALARM = (logic.SUSPECT, logic.STRONG)
CALM = (logic.NOTHING, logic.SOME)


def test_known_tricks_and_known_sites():
    assert _missed(SAMPLES["golpes"], ALARM) == []
    assert _missed(SAMPLES["legitimos"], CALM) == []


def test_second_sample_does_not_get_worse():
    """Amostra escrita antes de rodar a análise: mostra o que ela deixa passar, e isso é muito.

    Golpe em site sem marca conhecida, atrás de encurtador ou em formulário público não tem sinal no
    endereço. Os dois alarmes falsos são programas baixados do site oficial.
    """
    assert len(_missed(SAMPLES["segunda_golpes"], ALARM)) <= 15
    alarms = _missed(SAMPLES["segunda_legitimos"], CALM)
    assert len(alarms) <= 2 and all(text.endswith(".exe") for text, _ in alarms)


def _eml(sample: dict) -> bytes:
    lines = [f"From: {sample['de']}", f"Subject: {sample['assunto']}"]
    lines += [f"{key}: {value}" for key, value in sample["cabecalhos"].items()]
    lines += ["Content-Type: multipart/mixed; boundary=b", "", "--b"]
    lines += ["Content-Type: text/html; charset=utf-8", "", sample["html"], "--b"]
    if sample["arquivo"]:
        lines += [
            f'Content-Disposition: attachment; filename="{sample["arquivo"]}"',
            "",
            "x",
            "--b",
        ]
    return "\r\n".join(lines).encode() + b"--\r\n"


def test_measured_emails():
    """Vinte mensagens inventadas; os erros conhecidos ficam escritos, sem disfarce."""
    wrong = [
        sample["nome"]
        for sample in SAMPLES["emails"]
        if (logic.analyze_email(_eml(sample)).verdict in ALARM) != sample["golpe"]
    ]
    assert wrong == [
        # alarmes falsos: três indícios leves, resposta para o Gmail e envio por plataforma
        "lista de discussão",
        "cobrança escolar com urgência",
        "vaga por plataforma",
        # golpes que passam: só conversa, sem link, e site sem marca conhecida
        "troca de dados bancários por texto simples",
        "prêmio em site sem marca",
    ]


def test_real_process_without_network():
    """Processo novo, com toda conexão e consulta de nome vigiada pelo próprio Python."""
    code = f"""
import sys
def watch(event, args):
    # Ao ser importado, o urllib3 (do tldextract) testa se há IPv6 na própria máquina; nada sai dela
    local = event == "socket.__new__" or (event == "socket.bind" and args[1] == ("::1", 0))
    if not local and event.startswith(("socket.", "urllib.", "http.", "subprocess.", "os.system")):
        raise SystemExit("usou " + event)
sys.addaudithook(watch)
from {PACKAGE} import logic
logic.analyze_link("https://www.p\\u0430ypal.com.br.exemplo.xyz/?u=https://bit.ly/a")
logic.analyze_email(b"From: a@b.com\\r\\nContent-Type: text/html\\r\\n\\r\\n"
    b"<img src=http://b.com/a><script src=http://b.com/a></script><a href=http://b.com>www.a.com</a>")
print("ok", "PySide6" in sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert (result.stdout.split(), result.stderr) == (["ok", "False"], "")
