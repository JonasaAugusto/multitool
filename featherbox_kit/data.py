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
from pathlib import Path
from typing import Any, Protocol

from .files import FileError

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


def _copy(value: Any) -> Any:
    """Cópia com os mesmos limites do que é gravado: recusa o que não cabe em JSON UTF-8."""
    return json.loads(json.dumps(value, ensure_ascii=False).encode("utf-8"))


class MemoryData:
    """Guarda só enquanto o programa estiver aberto. Nada vai para o disco."""

    def __init__(self) -> None:
        self._memory: _Collections = {}
        self._lock = threading.RLock()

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
        with self._lock:
            collections = self._load()
            collections.setdefault(collection, {})[item_id] = value
            self._store(collections)

    def item(self, collection: str, item_id: str) -> Any:
        with self._lock:
            return _copy(self._load().get(collection, {}).get(item_id))

    def items(self, collection: str) -> list[tuple[str, Any]]:
        with self._lock:
            found = self._load().get(collection, {})
            return [(key, _copy(value)) for key, value in found.items() if value is not None]

    def remove(self, collection: str, item_id: str) -> None:
        with self._lock:
            collections = self._load()
            if item_id in collections.get(collection, {}):
                del collections[collection][item_id]
                self._store(collections)

    # -- onde os dados ficam ------------------------------------------------
    def _load(self) -> _Collections:
        return self._memory

    def _store(self, collections: _Collections) -> None:
        self._memory = collections


class JsonData(MemoryData):
    """Guarda em um arquivo JSON escolhido por quem usa a ferramenta.

    ATENÇÃO: o arquivo NÃO é cifrado. Quem conseguir abri-lo lê tudo; não guarde senhas nele.

    O arquivo só é criado na primeira gravação e é trocado de uma vez: se a gravação falhar, o
    conteúdo anterior continua lá. Um arquivo ilegível levanta ``FileError`` e nunca é
    sobrescrito. Use um arquivo por ferramenta, aberto por um programa de cada vez.
    """

    def __init__(self, path: Path | str) -> None:
        super().__init__()
        self.path = Path(path)

    def _load(self) -> _Collections:
        try:
            # utf-8-sig: o Bloco de Notas pode ter acrescentado a marca no início.
            collections = json.loads(self.path.read_text(encoding="utf-8-sig"))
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
            target.parent.mkdir(parents=True, exist_ok=True)
            handle, partial = tempfile.mkstemp(
                prefix=f"{target.name}.", suffix=".part", dir=target.parent
            )
            with os.fdopen(handle, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(partial, target)
        except OSError as error:
            raise FileError(f"Não foi possível gravar os dados em {self.path}") from error
        finally:
            if partial is not None:
                with contextlib.suppress(OSError):  # depois da troca, ele já não existe
                    os.unlink(partial)
