"""De onde vêm as atualizações e quais assinaturas o app aceita.

São constantes do programa de propósito: nada aqui é lido do ambiente nem de arquivo, para que
ninguém aponte um Featherbox instalado para outro endereço ou outra chave.
"""

from __future__ import annotations

SCHEME = "https"
# "*." aceita qualquer nome abaixo do domínio; sem ele, só o nome exato.
HOSTS: tuple[str, ...] = ("github.com", "*.githubusercontent.com")

PAGE_URL = "https://github.com/JonasaAugusto/multitool/releases/latest"
LATEST_URL = f"{PAGE_URL}/download/latest.json"
DOWNLOAD_PREFIX = "https://github.com/JonasaAugusto/multitool/releases/download/"
INSTALLER_NAME = "Featherbox-Setup.exe"

# Ed25519, 32 bytes em base64: a principal e a reserva. Vazia, o app não procura atualização.
PUBLIC_KEYS: tuple[str, ...] = (
    "JvrctiIUNwOHvrQL2krF9k1onf2AGDzf6nq3HI4LI9M=",
    "c1hg4j/0nifhuDEnek0YnwdGcZ/xeHbcnsk+qbRaeN8=",
)
