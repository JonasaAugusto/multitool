"""Modelo de embeddings da busca local: arquivos, download sob demanda e codificação.

Modelo: intfloat/multilingual-e5-small (licença MIT), versão ONNX quantizada em 8 bits.
Bibliotecas (numpy, onnxruntime, sentencepiece, httpx) só são importadas dentro das funções que as
usam: nada disso pode carregar na inicialização do app.
"""

from __future__ import annotations

import hashlib
import importlib.util
import ssl
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REQUIRED_MODULES = ("numpy", "onnxruntime", "sentencepiece")
_CHUNK = 256 * 1024
MAX_TOKENS = 256
_BATCH = 8


@dataclass(frozen=True)
class ModelFile:
    name: str  # nome local
    remote: str  # caminho no repositório
    size: int
    sha256: str


@dataclass(frozen=True)
class ModelSpec:
    id: str  # identifica os vetores no banco; mude se o modelo mudar
    repository: str
    revision: str
    dimensions: int
    files: tuple[ModelFile, ...]
    base_url: str = "https://huggingface.co"

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    def url(self, file: ModelFile) -> str:
        return f"{self.base_url}/{self.repository}/resolve/{self.revision}/{file.remote}"


# Revisão e hashes fixos: o que é baixado é exatamente o que foi testado.
E5_SMALL = ModelSpec(
    id="multilingual-e5-small-qint8@614241f6",
    repository="intfloat/multilingual-e5-small",
    revision="614241f622f53c4eeff9890bdc4f31cfecc418b3",
    dimensions=384,
    files=(
        ModelFile(
            "model.onnx",
            "onnx/model_qint8_avx512_vnni.onnx",
            118346824,
            "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88",
        ),
        ModelFile(
            "sentencepiece.bpe.model",
            "sentencepiece.bpe.model",
            5069051,
            "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
        ),
    ),
)


class ModelError(Exception):
    """Mensagem em português, segura para mostrar ao usuário."""


class DownloadCancelled(ModelError):
    pass


@dataclass
class Progress:
    done: int = 0
    total: int = 0

    @property
    def percent(self) -> int:
        return min(100, int(100 * self.done / self.total)) if self.total else 0


def missing_modules() -> list[str]:
    """Verifica a presença sem importar."""
    return [name for name in REQUIRED_MODULES if importlib.util.find_spec(name) is None]


def is_installed(folder: Path, spec: ModelSpec) -> bool:
    """Presença e tamanho; o SHA-256 é conferido no download."""
    try:
        return all((folder / f.name).stat().st_size == f.size for f in spec.files)
    except OSError:
        return False


def remove(folder: Path, spec: ModelSpec) -> None:
    for file in spec.files:
        (folder / file.name).unlink(missing_ok=True)
        (folder / f"{file.name}.part").unlink(missing_ok=True)


def download(folder: Path, spec: ModelSpec, progress: Progress, cancel: threading.Event) -> None:
    """Baixa o que falta e confere tamanho e SHA-256. Bloqueia: rode fora da interface.

    Só deve ser chamado em resposta a um clique do usuário.
    """
    import httpx

    progress.total = spec.size
    progress.done = 0
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # Repositório de certificados do Windows (antivírus e proxies que inspecionam HTTPS).
        trust = ssl.create_default_context()
        with httpx.Client(follow_redirects=True, timeout=60.0, verify=trust) as client:
            for file in spec.files:
                target = folder / file.name
                if target.is_file() and target.stat().st_size == file.size:
                    progress.done += file.size
                    continue
                _download_file(client, spec.url(file), target, file, progress, cancel)
    except httpx.HTTPError as error:
        raise ModelError(f"Falha na conexão ({type(error).__name__}). Tente de novo.") from error
    except OSError as error:
        raise ModelError(f"Não foi possível gravar o modelo: {error.strerror or error}") from error


def _download_file(client, url: str, target: Path, file: ModelFile, progress, cancel) -> None:
    part = target.with_name(f"{target.name}.part")
    digest = hashlib.sha256()
    received = 0
    try:
        with client.stream("GET", url) as response:
            if response.status_code != 200:
                raise ModelError(f"O servidor respondeu HTTP {response.status_code}.")
            with part.open("wb") as stream:
                for block in response.iter_bytes(_CHUNK):
                    if cancel.is_set():
                        raise DownloadCancelled("Download interrompido.")
                    received += len(block)
                    if received > file.size:
                        break
                    stream.write(block)
                    digest.update(block)
                    progress.done += len(block)
        if received != file.size or digest.hexdigest() != file.sha256:
            raise ModelError(f"{file.name} chegou incompleto ou corrompido. Baixe novamente.")
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


class Encoder:
    """Texto -> vetor unitário. Criar carrega cerca de 150 MB; descarte quando ocioso."""

    def __init__(self, folder: Path) -> None:
        import numpy
        import onnxruntime
        import sentencepiece

        self._np = numpy
        # Lido em memória: o sentencepiece não abre caminhos com acento no Windows.
        self._tokenizer = sentencepiece.SentencePieceProcessor(
            model_proto=(folder / "sentencepiece.bpe.model").read_bytes()
        )
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        self._session = onnxruntime.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {item.name for item in self._session.get_inputs()}

    def _ids(self, text: str) -> list[int]:
        # Numeração do XLM-RoBERTa: <s>=0, <pad>=1, </s>=2, <unk>=3 e peças deslocadas em 1.
        pieces = self._tokenizer.encode(text.strip(), out_type=int)[: MAX_TOKENS - 2]
        return [0, *(3 if piece == 0 else piece + 1 for piece in pieces), 2]

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        """Os textos já devem trazer o prefixo do e5 ("query: " ou "passage: ")."""
        np = self._np
        result: list[list[float]] = []
        for start in range(0, len(texts), _BATCH):
            batch = [self._ids(t) for t in texts[start : start + _BATCH]]
            length = max(map(len, batch))
            ids = np.full((len(batch), length), 1, dtype=np.int64)
            mask = np.zeros((len(batch), length), dtype=np.int64)
            for row, tokens in enumerate(batch):
                ids[row, : len(tokens)] = tokens
                mask[row, : len(tokens)] = 1
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self._inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run(None, feed)[0]
            pooled = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1)[:, None]
            pooled /= np.linalg.norm(pooled, axis=1, keepdims=True)
            result.extend(pooled.astype(np.float32).tolist())
        return result
