"""O pyrage (age em Rust) abre o que o Featherbox cifra, e o contrário.

Fica na raiz porque o pyrage é só dos testes. Ele escolhe o custo pela máquina e pode usar 1 GiB por
operação: por isso são poucos casos.
"""

import io
import subprocess
import sys

import pyrage
import pytest

from featherbox.tools.cripto_arquivos import age_format as age

PASSWORD = "maçã fictícia à prova"
LARGE = bytes(range(256)) * 800  # 200 KB: quatro blocos


def encrypted(content, **cost):
    out = io.BytesIO()
    with age.encrypting(out, PASSWORD, **cost) as writer:
        writer.write(content)
    return out.getvalue()


def decrypted(data):
    reader = age.decrypting(io.BytesIO(data), PASSWORD)
    return b"".join(iter(lambda: reader.read(50_000), b""))


@pytest.mark.parametrize(
    ("content", "cost"),
    [(b"", {"log_n": 10}), (b"x", {"log_n": 10}), (LARGE, {})],
    ids=["vazio", "1 byte", "200 KB com o custo padrão"],
)
def test_pyrage_opens_what_we_encrypt(content, cost):
    assert pyrage.passphrase.decrypt(encrypted(content, **cost), PASSWORD) == content


@pytest.mark.parametrize(
    ("content", "armored"),
    [(b"", False), (b"x", True), (LARGE, False), (LARGE, True)],
    ids=["vazio", "1 byte com armadura", "200 KB", "200 KB com armadura"],
)
def test_we_open_what_pyrage_encrypts(content, armored):
    data = pyrage.passphrase.encrypt(content, PASSWORD, armored=armored)
    assert data.startswith(b"-----BEGIN" if armored else b"age-encryption.org/v1\n")
    assert decrypted(data) == content


def test_both_refuse_the_wrong_password_and_a_cut_file():
    data = encrypted(LARGE, log_n=10)
    with pytest.raises(pyrage.DecryptError):
        pyrage.passphrase.decrypt(data, "outra senha")
    with pytest.raises(age.WrongPassword):
        age.decrypting(io.BytesIO(data), "outra senha")
    cut = data[:-1]
    with pytest.raises(pyrage.DecryptError):
        pyrage.passphrase.decrypt(cut, PASSWORD)
    with pytest.raises(age.PayloadError):
        decrypted(cut)


def test_the_tool_does_not_use_pyrage():
    code = (
        "import sys; from featherbox.tools.cripto_arquivos import age_format, armor; "
        "sys.exit('pyrage' in sys.modules)"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
