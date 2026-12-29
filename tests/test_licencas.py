"""O que o app distribui ou sabe baixar consta nos avisos, e nada distribuído é GPL ou AGPL.

A igualdade entre o THIRD-PARTY-NOTICES.md e o gerador é conferida em test_integracao.py.
"""

import ast
import importlib.util
import re
from importlib.metadata import distribution
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("gerar_avisos", ROOT / "scripts/gerar_avisos.py")
notices = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(notices)

REVISION = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
REPOSITORY = re.compile(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*")
GITHUB_FILE = re.compile(
    r"https://(?:raw\.githubusercontent\.com/([\w.-]+/[\w.-]+)/"
    r"|github\.com/([\w.-]+/[\w.-]+)/releases/download/([\w.-]+)/)"
)
# Têm SHA-256 e não baixam modelo.
NOT_A_MODEL = {
    "featherbox/selftest.py",  # vetor de teste do Argon2id
    "featherbox_kit/transcription/cuda.py",  # cuBLAS: em "O que não é distribuído"
    "featherbox_kit/gpu.py",  # DirectML: idem
}


def origins(source: str) -> set[str]:
    """Repositório, revisão, versão e arquivo que o código sabe baixar."""
    texts = [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    if not any(SHA256.fullmatch(text) for text in texts):  # todo download tem hash fixo
        return set()
    found = {text for text in texts if REVISION.fullmatch(text)}
    github = [match for text in texts if (match := GITHUB_FILE.match(text))]
    for raw, release, tag in (match.groups() for match in github):
        found |= {part for part in (raw, release, tag) if part}
    if github:  # uma versão pode ter vários modelos: cada arquivo precisa constar
        found |= {text for text in texts if re.fullmatch(r"[\w.-]+\.onnx", text)}
    else:
        # "onnx/modelo.onnx" é um arquivo dentro do repositório.
        found |= {t for t in texts if REPOSITORY.fullmatch(t) and not t.endswith(".onnx")}
    return found


def downloads() -> dict[str, set[str]]:
    result = {}
    for folder in ("featherbox", "featherbox_kit"):
        for file in (ROOT / folder).rglob("*.py"):
            name = file.relative_to(ROOT).as_posix()
            if "tests" in file.parts or name in NOT_A_MODEL:
                continue
            source = file.read_text("utf-8")
            if SHA256.search(source):
                result[name] = origins(source)
    return result


def announced() -> str:
    """Só as tabelas do que é baixado, para uma citação em outro lugar não contar."""
    text = notices.NOTICES.read_text("utf-8")
    return text.split("## Modelos baixados", 1)[1].split("## O que não é distribuído", 1)[0]


def test_every_model_the_app_downloads_is_in_the_notices():
    table, found = announced(), downloads()
    assert len(found) >= 7
    for name, parts in found.items():
        assert parts, f"{name}: tem SHA-256, mas a origem do arquivo não foi reconhecida"
        missing = sorted(part for part in parts if part not in table)
        assert not missing, f"{name}: ponha em scripts/gerar_avisos.py: {missing}"


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            'REPOSITORY = "autora/modelo-novo"\nREVISION = "' + "ab" * 20 + '"\n',
            {"autora/modelo-novo", "ab" * 20},
        ),
        (
            'URL = "https://github.com/autor/projeto/releases/download/v9.1/"\nF = "novo.onnx"\n',
            {"autor/projeto", "v9.1", "novo.onnx"},
        ),
    ],
)
def test_an_invented_model_is_noticed(code, expected):
    found = origins(code + 'HASH = "' + "cd" * 32 + '"\n')
    assert found == expected
    assert not any(part in announced() for part in found)


def test_tools_without_a_chosen_model_have_no_notice():
    text = notices.NOTICES.read_text("utf-8")
    assert "separar_voz" not in text and "texto_voz" not in text


def _gpl(text: str) -> bool:
    return bool(re.search(r"(?<!L)GPL|(?<!Lesser )General Public License|Affero", text))


def test_nothing_distributed_is_gpl_or_agpl():
    """Os metadados crus também contam: OVERRIDES não pode esconder uma licença."""
    accepted = {"pyinstaller", "pyside6-essentials", "shiboken6"}
    assert notices.GPL_ACCEPTED == accepted
    for name, (_version, found) in notices.licenses().items():
        metadata = distribution(name).metadata
        raw = [metadata.get("License-Expression") or "", *(metadata.get_all("Classifier") or [])]
        raw += (metadata.get("License") or "").splitlines()[:1]
        if _gpl(found) or any(map(_gpl, raw)):
            assert name in accepted, f"{name}: {found}"
    for name in accepted - {"pyinstaller"}:
        assert notices.OVERRIDES[name].startswith("LGPL-3.0-only")


@pytest.mark.parametrize("license", ["GPL-3.0-only", "AGPL-3.0-or-later"])
def test_generator_refuses_an_incompatible_package(monkeypatch, license):
    monkeypatch.setitem(notices.OVERRIDES, "loguru", license)
    with pytest.raises(SystemExit, match="incompatível"):
        notices.licenses()
