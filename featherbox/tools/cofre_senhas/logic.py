"""Cofre de senhas sobre os dados da ferramenta: ``Vault(JsonData("cofre.json"))``.

Tudo chega ao armazenamento já cifrado (veja ``vault_format``): nem os títulos aparecem nele.

Limites que quem usa precisa conhecer:

- Bloquear descarta a chave e a lista, mas o Python não garante apagar as cópias que ficaram na
  memória do processo (textos não podem ser zerados).
- Um registro apagado, ou uma versão antiga devolvida por quem altera o armazenamento, não é
  detectado no formato 1.
"""

from __future__ import annotations

import threading
import time
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from featherbox_kit.data import DataStore

from . import vault_format as fmt
from .vault_format import (
    DEFAULT,
    KdfParams,
    VaultDamaged,
    VaultError,
    VaultLocked,
    WrongPassword,
)

__all__ = [
    "DEFAULT",
    "Entry",
    "KdfParams",
    "Vault",
    "VaultDamaged",
    "VaultError",
    "VaultLocked",
    "WrongPassword",
]

HEADER = "cofre"
RECORDS = "registros"
_TEXTS = ("title", "username", "password", "url", "notes")


@dataclass(frozen=True)
class Entry:
    """Um item do cofre. Senha e anotações ficam fora do ``repr``."""

    id: str
    title: str
    username: str = ""
    password: str = field(default="", repr=False)
    url: str = ""
    notes: str = field(default="", repr=False)
    updated_at: float = 0.0


def _entry(item_id: str, content: dict[str, Any]) -> Entry:
    updated_at = content.get("updated_at")
    if (
        content.keys() != {*_TEXTS, "updated_at"}
        or any(type(content[name]) is not str for name in _TEXTS)
        or type(updated_at) not in (int, float)
    ):
        raise VaultDamaged("Um item do cofre está danificado.")
    return Entry(id=item_id, **content)


def _fold(text: str) -> str:
    """Forma para comparar: sem acentos e sem diferenciar maiúsculas."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


class Vault:
    """O cofre guardado em ``data``. Começa bloqueado.

    Pode ser usado de mais de uma thread. As derivações (criar, abrir e trocar a senha) demoram e
    ocorrem fora da trava, para que ``lock`` nunca espere por elas; ele só espera uma gravação em
    curso. Conferir e gravar é uma transação: outro programa não muda o cofre entre as duas coisas.
    """

    def __init__(self, data: DataStore, *, params: KdfParams = DEFAULT) -> None:
        self._data = data
        self._params = params
        self._guard = threading.RLock()
        self._locks = 0  # quantas vezes foi bloqueado
        self._key: bytearray | None = None
        self._header: dict[str, Any] | None = None
        self._records: dict[str, Any] = {}  # como estão guardados, por id
        self._entries: dict[str, Entry] = {}
        self.unreadable = 0  # itens que não abriram; continuam guardados, sem alteração

    @property
    def exists(self) -> bool:
        return self._data.get(HEADER) is not None

    @property
    def is_open(self) -> bool:
        return self._key is not None

    # -- criar, abrir e bloquear --------------------------------------------
    def create(self, password: str) -> None:
        """Cria e abre. A senha já deve ter passado por ``featherbox_kit.passwords.check_new``."""
        self._check_absent()
        header, key = fmt.new_header(password, self._params)
        if not fmt.same_key(fmt.open_header(header, password), key):
            raise VaultError("A conferência do cofre novo falhou. Nada foi gravado.")
        with self._guard:
            with self._data.transaction():
                self._check_absent()  # outra janela pode ter criado um durante a derivação
                self._data.set(HEADER, header)
            self._open(header, key)

    def unlock(self, password: str) -> None:
        """Abre com a senha-mestra. Se já estava aberto, é bloqueado antes."""
        with self._guard:
            self.lock()
            locks = self._locks
        header = self._stored_header()
        key = fmt.open_header(header, password)
        with self._guard:
            if self._locks != locks:
                raise VaultLocked("O cofre foi bloqueado enquanto abria. Tente de novo.")
            self._open(header, key)

    def lock(self) -> None:
        """Descarta a chave e a lista."""
        with self._guard:
            self._locks += 1
            if self._key is not None:
                self._key[:] = bytes(len(self._key))
            self._key = self._header = None
            self._records = {}
            self._entries = {}
            self.unreadable = 0

    def change_password(self, current: str, new: str) -> None:
        """Troca a senha-mestra. Só o cabeçalho é regravado; os registros continuam os mesmos.

        A nova já deve ter passado por ``featherbox_kit.passwords.check_new``. Cópias antigas dos
        dados continuam abrindo com a senha antiga.
        """
        stored = self._stored_header()
        key = fmt.open_header(stored, current)  # cópia própria: lock pode zerar a outra
        header = fmt.rewrap(stored, key, new, self._params)
        if not fmt.same_key(fmt.open_header(header, new), key):
            raise VaultError("A conferência da senha nova falhou. Nada foi gravado.")
        with self._guard:
            with self._data.transaction():
                self._check_header(stored)
                if self.is_open:
                    self._check_header(self._header)
                self._data.set(HEADER, header)
            if self.is_open:
                self._header = header

    def _check_absent(self) -> None:
        if self.exists:
            raise VaultError("Já existe um cofre aqui.")
        if self._data.items(RECORDS):
            raise VaultDamaged(
                "Há itens guardados, mas falta o cabeçalho do cofre. Criar outro por cima "
                "impediria recuperá-los; restaure uma cópia de segurança."
            )

    def _stored_header(self) -> dict[str, Any]:
        header = self._data.get(HEADER)
        if header is None:
            if self._data.items(RECORDS):
                raise VaultDamaged(
                    "Falta o cabeçalho do cofre. Restaure uma cópia de segurança para abri-lo."
                )
            raise VaultError("Ainda não há um cofre aqui.")
        return header

    def _check_header(self, expected: dict[str, Any] | None) -> None:
        """Antes de gravar: o cabeçalho guardado ainda é o esperado?

        Um backup restaurado ou outra janela pode tê-lo trocado. Gravar assim misturaria dois
        cofres ou desfaria a troca da senha.
        """
        if self._data.get(HEADER) != expected:
            self.lock()
            raise VaultLocked(
                "O cofre guardado mudou: a senha-mestra foi trocada em outra janela ou uma cópia "
                "foi restaurada. Nada foi gravado; abra-o de novo."
            )

    def _open(self, header: dict[str, Any], key: bytearray) -> None:
        records = dict(self._data.items(RECORDS))
        entries = {}
        for item_id, record in records.items():
            try:
                entries[item_id] = _entry(
                    item_id, fmt.open_record(key, header["id"], item_id, record)
                )
            except VaultError:
                continue  # um item danificado não impede o acesso aos outros
        self._header, self._key = header, key
        self._records, self._entries = records, entries
        self.unreadable = len(records) - len(entries)

    def _opened(self) -> tuple[bytearray, str]:
        """(chave, id do cofre); recusa o cofre bloqueado."""
        if self._key is None or self._header is None:
            raise VaultLocked("O cofre está bloqueado. Digite a senha-mestra.")
        return self._key, self._header["id"]

    # -- itens --------------------------------------------------------------
    def entries(self) -> list[Entry]:
        """Os itens, em ordem de título."""
        with self._guard:
            self._opened()
            return sorted(self._entries.values(), key=lambda entry: _fold(entry.title))

    def search(self, text: str) -> list[Entry]:
        """Itens com todas as palavras no título, usuário, endereço ou anotações.

        A senha nunca entra na busca: o resultado revelaria parte dela a quem olha a tela.
        """
        words = _fold(text).split()
        return [
            entry
            for entry in self.entries()
            if all(
                word in _fold("\n".join((entry.title, entry.username, entry.url, entry.notes)))
                for word in words
            )
        ]

    def add(self, entry: Entry) -> Entry:
        """Guarda um item novo e o devolve com o id e a data. O id recebido é ignorado."""
        with self._guard:
            with self._data.transaction():
                self._opened()
                self._check_header(self._header)
                entry, record = self._put(replace(entry, id=uuid.uuid4().hex))
            return self._remember(entry, record)

    def update(self, entry: Entry) -> Entry:
        """Troca o item de mesmo id e o devolve com a data nova."""
        with self._guard:
            with self._data.transaction():
                self._check_current(entry.id)
                entry, record = self._put(entry)
            return self._remember(entry, record)

    def remove(self, entry_id: str) -> None:
        """Exclui de vez."""
        with self._guard:
            with self._data.transaction():
                self._check_current(entry_id)
                self._data.remove(RECORDS, entry_id)
            del self._records[entry_id], self._entries[entry_id]

    def _put(self, entry: Entry) -> tuple[Entry, Any]:
        """Cifra e grava. Só vale quando a transação termina: até lá, a lista não muda."""
        if not entry.title.strip():
            raise VaultError("Dê um título ao item.")
        entry = replace(entry, updated_at=time.time())
        key, vault_id = self._opened()
        content = asdict(entry)
        del content["id"]
        record = fmt.seal(key, vault_id, entry.id, content)
        if _entry(entry.id, fmt.open_record(key, vault_id, entry.id, record)) != entry:
            raise VaultError("A conferência do item falhou. Nada foi gravado.")
        self._data.put(RECORDS, entry.id, record)
        return entry, record

    def _remember(self, entry: Entry, record: Any) -> Entry:
        self._records[entry.id], self._entries[entry.id] = record, entry
        return entry

    def _check_current(self, entry_id: str) -> None:
        """Recusa mexer em um item que outra janela alterou depois de lido aqui."""
        key, _ = self._opened()
        self._check_header(self._header)
        if entry_id not in self._entries:
            raise VaultError("Este item não está mais no cofre.")
        if self._data.item(RECORDS, entry_id) != self._records[entry_id]:
            assert self._header is not None
            self._open(self._header, key)
            raise VaultError(
                "Este item foi alterado em outra janela. A lista foi atualizada; confira e tente "
                "de novo."
            )
