"""Entrega de um arquivo de uma tela para outra, sem que uma conheça a outra. Sem Qt.

Quem tem o arquivo pergunta ``ctx.can_send("audio")`` e chama ``ctx.send_file("audio", caminho,
nome)``. Quem monta as telas decide o destino, que recebe um ``FileOffer``.

Não é um ``Event`` porque a recusa precisa voltar para quem ofereceu, e um evento não devolve
resposta.
"""

from __future__ import annotations

import re
import stat
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

KINDS = ("audio",)
_RESERVED = re.compile(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])", re.IGNORECASE)


class HandoffError(Exception):
    """A entrega não aconteceu. A mensagem pode ser mostrada ao usuário."""


def safe_name(name: str) -> str:
    """Só o nome base, sem caracteres nem nomes que o Windows reserva."""
    name = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip(" .")
    if not name:
        return "arquivo"
    if _RESERVED.fullmatch(name.split(".", 1)[0].rstrip()):
        name = f"_{name}"
    suffix = Path(name).suffix[:20]
    return Path(name).stem[: 150 - len(suffix)] + suffix


def _without_controls(name: str) -> str:
    """Tira controles e marcas invisíveis, como a que inverte a ordem do texto na tela."""
    return "".join(char for char in str(name) if unicodedata.category(char)[0] != "C")


@dataclass(frozen=True)
class FileOffer:
    """Um arquivo oferecido a outra tela, conferido ao ser criado.

    O arquivo continua sendo de quem ofereceu: quem recebe só lê, não move nem apaga. Ele pode
    sumir depois da entrega; quem recebe confere de novo na hora de usar.

    name serve para mostrar e para sugerir o nome da saída. Nem ele nem o caminho aparecem no
    ``repr``, para não irem parar no log.
    """

    kind: str
    path: Path = field(repr=False)
    name: str = field(repr=False)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise HandoffError("Este tipo de arquivo não pode ser enviado para outra tela.")
        path = Path(self.path)
        if not path.is_absolute():
            raise HandoffError("O arquivo precisa ser informado com o caminho completo.")
        try:
            info = path.stat()
        except (OSError, ValueError):
            raise HandoffError("O arquivo não existe mais ou não pode ser lido.") from None
        if not stat.S_ISREG(info.st_mode):
            raise HandoffError("O item escolhido não é um arquivo.")
        if not info.st_size:
            raise HandoffError("O arquivo está vazio.")
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "name", safe_name(_without_controls(self.name)))
