"""Dados salvos de uma ferramenta: valores simples e coleções de registros.

No Featherbox, ``ctx.data`` é o banco cifrado do aplicativo. Fora dele há duas opções com os
mesmos métodos: ``MemoryData``, que some ao fechar, e ``JsonData``, que grava em um arquivo.

Os valores são sempre dados JSON: textos, números, booleanos, listas e dicionários com chaves de
texto. ``None`` equivale a não haver registro.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

from .files import FileError, exclusive, patiently

_KV = "_kv"
_Collections = dict[str, dict[str, Any]]


class DataStore(Protocol):
    """O que uma ferramenta pode esperar de ``ctx.data``."""

    def get(self, key: str, default: Any = None) -> Any: ...

    def set(self, key: str, value: Any) -> None: ...

    def delete(self, key: str) -> None: ...

    def add(self, collection: str, value: Any) -> str:
        """Cria um registro e devolve o id dele."""
        ...

    def put(self, collection: str, item_id: str, value: Any) -> None:
        """Cria ou atualiza. Atualizar mantém a posição do registro na coleção."""
        ...

    def item(self, collection: str, item_id: str) -> Any:
        """O registro, ou None se não existir."""
        ...

    def items(self, collection: str) -> list[tuple[str, Any]]:
        """Pares (id, valor), do mais antigo para o mais novo."""
        ...

    def remove(self, collection: str, item_id: str) -> None: ...

    def transaction(self) -> contextlib.AbstractContextManager[None]:
        """Leituras e gravações em bloco: ninguém grava no meio, e tudo vale ou nada vale.

        Serve para conferir algo e gravar conforme o que foi lido. O que foi gravado só vale depois
        do ``with``, que pode falhar ao terminar; um erro dentro dele desfaz tudo. Uma transação
        dentro de outra faz parte da primeira. Não espere pelo usuário nem pela rede dentro dela.
        """
        ...


def _copy(value: Any) -> Any:
    """Cópia com os mesmos limites do que é gravado: recusa o que não cabe em JSON UTF-8."""
    return json.loads(json.dumps(value, ensure_ascii=False).encode("utf-8"))


class MemoryData:
    """Guarda só enquanto o programa estiver aberto. Nada vai para o disco."""

    def __init__(self) -> None:
        self._memory: _Collections = {}
        self._lock = threading.RLock()
        self._draft: _Collections | None = None  # o conteúdo durante uma transação
        self._changed = False

    # -- chave/valor --------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        found = self.item(_KV, key)
        return default if found is None else found

    def set(self, key: str, value: Any) -> None:
        self.put(_KV, key, value)

    def delete(self, key: str) -> None:
        self.remove(_KV, key)

    # -- coleções -----------------------------------------------------------
    def add(self, collection: str, value: Any) -> str:
        item_id = uuid.uuid4().hex
        self.put(collection, item_id, value)
        return item_id

    def put(self, collection: str, item_id: str, value: Any) -> None:
        value = _copy(value)
        with self.transaction():
            self._current().setdefault(collection, {})[item_id] = value
            self._changed = True

    def item(self, collection: str, item_id: str) -> Any:
        with self._lock:
            return _copy(self._current().get(collection, {}).get(item_id))

    def items(self, collection: str) -> list[tuple[str, Any]]:
        with self._lock:
            found = self._current().get(collection, {})
            return [(key, _copy(value)) for key, value in found.items() if value is not None]

    def remove(self, collection: str, item_id: str) -> None:
        with self._lock:
            if item_id not in self._current().get(collection, {}):
                return  # nada a gravar: não cria arquivo nem espera por outro programa
            with self.transaction():
                if self._current().get(collection, {}).pop(item_id, self) is not self:
                    self._changed = True

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            if self._draft is not None:
                yield
                return
            with self._exclusive():
                # Os valores nunca são alterados no lugar: basta copiar os dicionários.
                self._draft = {name: dict(items) for name, items in self._load().items()}
                self._changed = False
                try:
                    yield
                    if self._changed:
                        self._store(self._draft)
                finally:
                    self._draft = None

    def _current(self) -> _Collections:
        return self._load() if self._draft is None else self._draft

    # -- onde os dados ficam ------------------------------------------------
    def _exclusive(self) -> contextlib.AbstractContextManager[None]:
        """Impede que outro programa grave durante a transação."""
        return contextlib.nullcontext()

    def _load(self) -> _Collections:
        return self._memory

    def _store(self, collections: _Collections) -> None:
        self._memory = collections


class JsonData(MemoryData):
    """Guarda em um arquivo JSON escolhido por quem usa a ferramenta.

    ATENÇÃO: o arquivo NÃO é cifrado. Quem conseguir abri-lo lê tudo; não guarde senhas nele.

    O arquivo só é criado na primeira gravação e é trocado de uma vez: se a gravação falhar, o
    conteúdo anterior continua lá. Um arquivo ilegível levanta ``FileError`` e nunca é
    sobrescrito. Use um arquivo por ferramenta.

    Mais de um programa pode usar o arquivo: cada gravação relê o conteúdo com o arquivo travado.
    Se outro não o soltar em ``timeout`` segundos, levanta ``FileError`` sem gravar. A trava não
    vale entre computadores que sincronizam a pasta, nem sempre vale em pasta de rede (veja
    ``files.exclusive``) e não impede um editor de texto de gravar por cima.
    """

    def __init__(self, path: Path | str, *, timeout: float = 5.0) -> None:
        super().__init__()
        self.path = Path(path)
        self.timeout = timeout

    @contextlib.contextmanager
    def _exclusive(self) -> Iterator[None]:
        try:
            target = self.path.resolve()  # um atalho e o arquivo de verdade usam a mesma trava
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise FileError(f"Não foi possível gravar os dados em {self.path}") from error
        with exclusive(target, timeout=self.timeout):
            yield

    def _load(self) -> _Collections:
        try:
            # utf-8-sig: o Bloco de Notas pode ter acrescentado a marca no início.
            collections = json.loads(
                patiently(lambda: self.path.read_text(encoding="utf-8-sig"), self.path)
            )
        except FileNotFoundError:
            return {}
        except OSError as error:
            raise FileError(f"Não foi possível ler os dados em {self.path}") from error
        except (ValueError, RecursionError) as error:
            raise FileError(f"O arquivo de dados está ilegível: {self.path}") from error
        if not isinstance(collections, dict) or not all(
            isinstance(records, dict) for records in collections.values()
        ):
            raise FileError(f"O arquivo não é de dados de uma ferramenta: {self.path}")
        return collections

    def _store(self, collections: _Collections) -> None:
        content = json.dumps(collections, ensure_ascii=False, indent=2).encode("utf-8")
        partial = None
        try:
            target = self.path.resolve()  # se for um atalho, troca o arquivo de verdade
            handle, partial = tempfile.mkstemp(
                prefix=f"{target.name}.", suffix=".part", dir=target.parent
            )
            with os.fdopen(handle, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            patiently(lambda: os.replace(partial, target), target)
        except OSError as error:
            raise FileError(f"Não foi possível gravar os dados em {self.path}") from error
        finally:
            if partial is not None:
                with contextlib.suppress(OSError):  # depois da troca, ele já não existe
                    os.unlink(partial)
