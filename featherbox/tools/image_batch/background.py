"""Separa o assunto do fundo com o U²-Net, neste computador e num processo separado, sem Qt.

Nenhuma imagem sai do computador: a única conexão é a de ``download``, que só roda a pedido.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import signal
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from featherbox_kit import gpu as gpu_addon
from featherbox_kit.download import ModelError, ModelFile, Progress, fetch, is_complete
from featherbox_kit.inference import (
    InferenceError,
    default_threads,
    is_out_of_memory,
    limit_memory,
    open_session,
)
from featherbox_kit.processes import ProcessCancelled, ProcessError, run_process

from . import logic

if TYPE_CHECKING:
    from numpy import ndarray
    from PIL.Image import Image

SIDE = 320  # lado da entrada e da saída da rede
MEMORY_LIMIT = 3 * 1024**3  # imagem de 100 megapixels aberta, mais o modelo
_MEAN, _STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
# Atrás do que já é transparente: a média das fotos de treino, para a rede não ver um objeto ali.
_NEUTRAL = (124, 116, 104)
_FAINT = 0.1  # máximo abaixo disto: a rede não viu nada, e esticar a escala inventaria um assunto
_MAX_CRASHES = 3
_SUBJECT, _EDGE = 128, 64  # de 0 a 255: ponto do assunto e contorno suave que também é dele
_MIN_SHARE, _MAX_SHARE = 0.001, 0.98  # parte da imagem que o assunto pode ocupar
# Abrir o modelo na placa demora mais: com menos imagens que isto, o processador termina antes.
GPU_FROM = {"rapido": 8, "melhor": 4}
NOT_FOUND = "assunto não identificado. A imagem ficou de fora."

_RELEASE = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
_LICENSE = (
    "Modelo {name}, de Xuebin Qin e outros, sob a licença Apache-2.0, segundo o autor "
    "(github.com/xuebinqin/U-2-Net/issues/208). Conversão para ONNX feita por terceiro: "
    "github.com/danielgatis/rembg."
)


@dataclass(frozen=True)
class Model:
    """Tamanho e hash são fixos: o que é baixado e carregado é o que foi testado."""

    id: str
    label: str
    file: ModelFile
    url: str
    license: str


MODELS = {
    "rapido": Model(
        "rapido",
        "Rápido",
        ModelFile(
            "u2netp.onnx",
            4_574_861,
            "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8",
        ),
        _RELEASE + "u2netp.onnx",
        _LICENSE.format(name="U²-Net-p"),
    ),
    "melhor": Model(
        "melhor",
        "Melhor",
        ModelFile(
            "u2net.onnx",
            175_997_641,
            "8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491",
        ),
        _RELEASE + "u2net.onnx",
        _LICENSE.format(name="U²-Net"),
    ),
}


# -- modelos -----------------------------------------------------------------
def default_models_dir(env: Mapping[str, str] | None = None) -> Path:
    """Onde procurar e baixar os modelos fora do app. Não cria a pasta.

    A do Featherbox vem primeiro, para não baixar de novo o que ele já baixou.
    """
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    base = Path(local) if local else Path.home() / ".local" / "share"
    app = base / "Featherbox" / "models" / "image_batch"
    own = base / "image_batch" / "modelos"  # a mesma que StandaloneContext usa
    return app if any(locate(app, model) for model in MODELS.values()) else own


def locate(models_dir: Path, model: Model) -> Path | None:
    """Arquivo ONNX já baixado, ou None. Confere só o tamanho; o SHA-256 é de ``verify``."""
    folder = Path(models_dir) / model.id
    return folder / model.file.name if is_complete(folder, (model.file,)) else None


def verify(path: Path, model: Model) -> None:
    """Confere o SHA-256. Levanta ModelError se o arquivo não for exatamente o esperado."""
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as error:
        raise ModelError("O modelo que separa o fundo não foi encontrado. Baixe-o.") from error
    if digest != model.file.sha256:
        raise ModelError("O modelo que separa o fundo está corrompido. Baixe-o de novo.")


def download(models_dir: Path, model: Model, progress: Progress, cancel: threading.Event) -> Path:
    """Baixa o modelo, com retomada e SHA-256, e devolve o arquivo ONNX.

    Bloqueia: rode fora da thread da interface, e só quando o usuário pedir.
    """
    existing = locate(models_dir, model)
    if existing is not None:
        # fetch pula o arquivo de tamanho certo: sem isto, um modelo corrompido nunca seria trocado.
        try:
            verify(existing, model)
        except ModelError:
            existing.unlink(missing_ok=True)
    folder = Path(models_dir) / model.id
    return fetch(folder, [(model.url, model.file)], progress, cancel) / model.file.name


def remove(models_dir: Path, model: Model) -> None:
    """Apaga só a pasta deste modelo."""
    shutil.rmtree(Path(models_dir) / model.id, ignore_errors=True)


# -- máscaras ----------------------------------------------------------------
@dataclass(frozen=True)
class Mask:
    """Quanto cada ponto é do assunto, de 0 a 255, linha a linha, na imagem já orientada.

    É pequena e cobre a imagem inteira, sem guardar a proporção dela: a de um lote cabe na memória.
    """

    width: int
    height: int
    data: bytes

    def image(self, size: tuple[int, int]) -> Image:
        """A máscara no tamanho da imagem, em tons de cinza."""
        from PIL import Image

        small = Image.frombytes("L", (self.width, self.height), self.data)
        return small.resize(size, Image.Resampling.BILINEAR)

    def box(self, size: tuple[int, int]) -> tuple[int, int, int, int] | None:
        return subject_box(self, size)


def subject_box(mask: Mask, size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Retângulo do assunto numa imagem de tamanho ``size``, ou None se não há assunto claro.

    Arredonda para fora: na dúvida sobre um ponto da borda, ele entra.
    """
    from PIL import Image

    share = sum(value >= _SUBJECT for value in mask.data) / len(mask.data)
    if not _MIN_SHARE <= share <= _MAX_SHARE:
        return None
    small = Image.frombytes("L", (mask.width, mask.height), mask.data)
    box = small.point(lambda value: 255 if value >= _EDGE else 0).getbbox()
    assert box is not None
    (left, top, right, bottom), (width, height) = box, size
    return (
        left * width // mask.width,
        top * height // mask.height,
        -(-right * width // mask.width),
        -(-bottom * height // mask.height),
    )


def masks(
    paths: Sequence[Path],
    model: Model,
    models_dir: Path,
    *,
    cancel: threading.Event | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    gpu: Path | None = None,
    warn: Callable[[str], None] | None = None,
    target: Callable[..., None] | None = None,
) -> dict[Path, Mask | str]:
    """A máscara de cada imagem ou, se ela falhou, o motivo, que pode ser mostrado ao usuário.

    Um processo só abre o modelo e lê as imagens, uma por vez. Se uma delas o derrubar, outro
    continua da seguinte.

    ``gpu`` é a pasta do complemento da placa de vídeo (``featherbox_kit.gpu.locate``), usada a
    partir de ``GPU_FROM`` imagens. Se a placa falhar, o que falta é feito no processador, e
    ``warn`` recebe o aviso.

    Levanta ``logic.ImageError`` se o modelo não puder ser usado e
    ``ProcessCancelled`` no cancelamento. Bloqueia: chame fora da thread da interface.
    """
    waiting = list(dict.fromkeys(Path(path) for path in paths))
    if len(waiting) > logic.MAX_FILES:
        raise logic.ImageError(f"Limite de {logic.MAX_FILES} imagens por lote.")
    model_path = locate(models_dir, model)
    if model_path is None:
        raise logic.ImageError("O modelo que separa o fundo ainda não foi baixado.")
    total, crashes = len(waiting), 0
    results: dict[Path, Mask | str] = {}
    current: Path | None = None
    if gpu is not None and len(waiting) < GPU_FROM.get(model.id, 1):
        gpu = None

    def receive(kind: str, value: Any) -> None:
        nonlocal current
        if kind == "start":
            current = Path(value)
            return
        assert current is not None
        if isinstance(value, Mask) and value.box((value.width, value.height)) is None:
            value = f"{current.name}: {NOT_FOUND}"
        results[current] = value
        current = None
        if on_progress:
            on_progress(len(results), total)

    while waiting:
        before = len(results)
        task = {"paths": waiting, "model": model, "file": model_path, "gpu": gpu}
        try:
            run_process(
                target or worker, task, on_message=receive, cancel=cancel, name="separação do fundo"
            )
            break
        except ProcessCancelled:
            raise
        except ProcessError as error:
            left = [path for path in waiting if path not in results]
            if not left:  # só faltou a despedida
                break
            if gpu is not None:  # a culpa pode ser da placa: nenhuma imagem é dada por perdida
                gpu, waiting, current = None, left, None
                if warn:
                    warn(gpu_addon.FELL_BACK)
                continue
            if current is None and len(results) > before:
                current = left[0]  # caiu tão rápido que nem o aviso de início chegou
            if current is None:  # parou antes da primeira imagem: a culpa não é de nenhuma
                text = str(error)
                if "memória" in text and model.id != "rapido":
                    text += " Tente o modelo rápido."
                raise logic.ImageError(text) from error
            crashes += 1
            receive("result", f"{current.name}: {_crashed(model)}")
            waiting = [path for path in left if path not in results]
            if crashes == _MAX_CRASHES:
                for path in waiting:
                    receive("start", path)
                    receive("result", f"{path.name}: {_crashed(model)}")
                break
    return results


def _crashed(model: Model) -> str:
    hint = "" if model.id == "rapido" else " ou use o modelo rápido"
    return (
        "a separação do fundo parou de repente. Pode ter faltado memória: "
        f"feche outros programas{hint}."
    )


# -- processo separado -------------------------------------------------------
def worker(queue: Any, task: dict[str, Any]) -> None:
    """Alvo de ``run_process``. ``task``: paths, model, file (o arquivo ONNX) e gpu, opcional.

    Mensagens: ("start", caminho) e ("result", Mask ou texto) por imagem; no fim, ("done", None).
    ("error", texto) só se o modelo não puder ser usado ou, com ``gpu``, se a placa falhar.
    """
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # quem encerra este processo é o que o abriu
    # Antes do numpy: ele reserva memória para cada núcleo, e aqui só faz contas simples.
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    card = task.get("gpu")
    limit_memory(MEMORY_LIMIT if card is None else gpu_addon.MEMORY_LIMIT)
    model = task["model"]
    try:
        verify(task["file"], model)
        network = _load(task["file"]) if card is None else _load_gpu(card, task["file"])
    except Exception as error:  # o processo precisa sempre explicar por que parou
        queue.put(("error", _explain(error)))
        return
    for path in task["paths"]:
        queue.put(("start", path))
        try:
            result: Mask | str = _mask(path, network)
        except logic.ImageError as error:  # já traz o nome do arquivo
            result = str(error)
        except Exception as error:
            if card is not None:  # quem chamou refaz no processador
                queue.put(("error", _explain(error)))
                return
            result = f"{path.name}: {_explain(error)}"
            if is_out_of_memory(error) and model.id != "rapido":
                result += " Tente o modelo rápido."
        queue.put(("result", result))
    queue.put(("done", None))


def _explain(error: Exception) -> str:
    if is_out_of_memory(error):
        return "Faltou memória para separar o assunto. Feche outros programas."
    if isinstance(error, (InferenceError, ModelError, gpu_addon.GpuError)):
        return str(error)
    return f"Não foi possível separar o assunto ({type(error).__name__})."


def _load(path: Path) -> Callable[[ndarray], ndarray]:
    session = open_session(path, threads=default_threads())
    name, first = session.get_inputs()[0].name, session.get_outputs()[0].name
    return lambda data: session.run([first], {name: data})[0]


def _load_gpu(card: Path, path: Path) -> Callable[[ndarray], ndarray]:
    session = gpu_addon.open_session(card, path)
    name, first = session.get_inputs()[0].name, session.get_outputs()[0].name

    def network(data: ndarray) -> ndarray:
        import numpy as np

        found = session.run([first], {name: data})[0]
        if not np.isfinite(found).all():
            raise gpu_addon.GpuError("A placa de vídeo devolveu valores inválidos.")
        return found

    return network


def _mask(path: Path, network: Callable[[ndarray], ndarray]) -> Mask:
    import numpy as np
    from PIL import Image

    # O dobro do que a rede lê: a redução final ainda tem de onde tirar a média.
    image = logic.open_image(path, around=2 * SIDE)[0]
    image = image.resize((SIDE, SIDE), Image.Resampling.LANCZOS)
    if image.mode == "RGBA":
        behind = Image.new("RGBA", image.size, (*_NEUTRAL, 255))
        image = Image.alpha_composite(behind, image).convert("RGB")
    pixels = (np.asarray(image, np.float32) / 255 - np.float32(_MEAN)) / np.float32(_STD)
    found = network(pixels.transpose(2, 0, 1)[None])[0, 0]
    low, high = float(found.min()), float(found.max())
    if high > _FAINT and high > low:
        found = (found - low) / (high - low)
    data = np.rint(np.clip(found, 0, 1) * 255).astype(np.uint8)
    return Mask(data.shape[1], data.shape[0], data.tobytes())
