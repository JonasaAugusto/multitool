"""Placa de vídeo para modelos de imagem: complemento opcional, instalado só a pedido (sem Qt).

É o onnxruntime com DirectML, da Microsoft, que funciona em placas NVIDIA, AMD e Intel. Não faz
parte do Featherbox nem do executável: é baixado do PyPI, com hash fixo, depois do aviso ``NOTICE``.
O onnxruntime comum continua sendo o do app. O do complemento, de outra versão, só é carregado no
processo separado que vai usar a placa, por ``open_session``.

Uso: ``locate`` diz se está instalado e ``with_fallback`` refaz no processador, em outro processo,
se a placa falhar. As funções bloqueiam: chame fora da thread da interface.
"""

from __future__ import annotations

import base64
import hashlib
import os
import platform
import shutil
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .download import (
    DownloadCancelled,
    ModelError,
    ModelFile,
    Progress,
    check_space,
    downloaded_bytes,
    fetch,
    is_complete,
)
from .processes import ProcessCancelled, ProcessError, run_process

if TYPE_CHECKING:
    from onnxruntime import InferenceSession

PACKAGE = "onnxruntime-directml"
VERSION = "1.24.4"
FOLDER = "placa_de_video"  # comum às ferramentas
PAGE = f"https://pypi.org/project/{PACKAGE}/{VERSION}/"
LICENSE_PAGE = "https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4/License"
_PYTHON = (3, 12)  # o pacote é compilado para uma versão só
URL = (
    "https://files.pythonhosted.org/packages/88/ea/"
    "33814eb0ec96775eda4c1d30b0d86e91d7d2cd0d84c66d3915aef0e06fa3/"
    "onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl"
)
WHEEL = ModelFile(
    "onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl",
    25_111_930,
    "f2ecb68b7b7b259d2ef3112ae760149f9b5a1e7c0fbb73d539da6250a648a614",
)
# Só o necessário para rodar um modelo, e os avisos de licença. Todos são conferidos a cada uso.
FILES = tuple(
    ModelFile(f"onnxruntime/{name}", size, sha256)
    for name, size, sha256 in (
        (
            "LICENSE",
            1_094,
            "c250d6278f0b47a6439fb7592b08b58a55eb9f535aa49a1db63211c3f982b674",
        ),
        (
            "Privacy.md",
            2_490,
            "bfb7712b075f3f07e3ebee5dc2a296d1de32dbf71ad28663f73d1538cb6c3b08",
        ),
        (
            "ThirdPartyNotices.txt",
            331_175,
            "fb0af774b4d7cffc5b9d046f2aaeade2f37df2f80abf8033c95dfffcc77a8866",
        ),
        (
            "__init__.py",
            17_693,
            "bbcdff346dff000fbac075c1fe53b5d093a640e3e7d5362ac11de8d09a4eb124",
        ),
        (
            "capi/DirectML.dll",
            18_527_776,
            "b73972115320e906a49602f2027a3266622881b0d325ba685e0f165a9482a8d7",
        ),
        (
            "capi/__init__.py",
            251,
            "b91a78a4cb5fa1ac81859804b2216a1420f5dd8e8b528f3615d66c417f17f0b2",
        ),
        (
            "capi/_ld_preload.py",
            413,
            "962e9c6d9eb88437d49dd6ade26a6b516ce8c0b6b7450770d2ad84e7ab171701",
        ),
        (
            "capi/_pybind_state.py",
            1_533,
            "9db5299d49dcc01bf9a60240f32ba00d82510384d37c2d206983840f98c3f920",
        ),
        (
            "capi/build_and_package_info.py",
            63,
            "ca0da9d1a4c86a0c5d067fd5c2ee4ff66d5dda7acb45f90aa99aa0adcd758ff1",
        ),
        (
            "capi/onnxruntime.dll",
            21_111_832,
            "302c69f9779d63ef4ab90316e59444c4acbaca7fe3455020d79d10bcfcb00715",
        ),
        (
            "capi/onnxruntime_inference_collection.py",
            62_504,
            "657d8bc01fc290ecb4a5ebab814931423afbdbb59de63b5023c609d23aef8f00",
        ),
        (
            "capi/onnxruntime_providers_shared.dll",
            21_576,
            "f6bbae3af4c0673b0d1e6ca8db900dc85ad959a395b69d361038ec7995cc2652",
        ),
        (
            "capi/onnxruntime_pybind11_state.pyd",
            26_509_336,
            "40ed801d209e57751643581a8c70fe1a72a3df80b1ce88f26f7950cd1a83ac35",
        ),
        (
            "capi/onnxruntime_validation.py",
            6_949,
            "a7d02f7973eeefc07e15de303ad0528acbd6de56ae32641ff42c498abb6d7e4f",
        ),
        (
            "capi/version_info.py",
            34,
            "f269b55535c5f31831e8df2f14d7b44e28a4f6a760f55be2f5fdf66cf13d92dc",
        ),
    )
)
# A memória da placa também conta como memória reservada do processo: o maior modelo pediu 3,6 GB.
MEMORY_LIMIT = 8 * 1024**3

LABEL = "Usar a placa de vídeo"
NOTICE = (
    f"O complemento é o {PACKAGE} {VERSION}, da Microsoft, baixado do endereço oficial "
    "(files.pythonhosted.org). Ele não faz parte do Featherbox.\n\n"
    "Privacidade: suas imagens continuam sendo tratadas neste computador, e o Featherbox não envia "
    "nada. Mas a licença do DirectML, que vem dentro dele, diz que o programa pode coletar "
    "informações sobre o uso e enviá-las à Microsoft, e não encontramos como desligar isso só "
    "nele. O que sai depende também dos dados de diagnóstico, nas configurações do Windows.\n\n"
    "O ONNX Runtime é MIT. O DirectML é proprietário e, ao usá-lo, você aceita os termos da "
    f"Microsoft: {LICENSE_PAGE}\n\n"
    "Sem o complemento, tudo continua funcionando no processador. Dá para removê-lo quando quiser."
)
FELL_BACK = (
    "A placa de vídeo falhou, e o trabalho foi refeito no processador, como de costume. Se isso "
    "se repetir, remova o complemento da placa de vídeo e instale de novo."
)
NOT_INSTALLED = (
    "O complemento da placa de vídeo não está instalado: o trabalho vai ser feito no processador."
)
NO_HARDWARE = (
    "A placa de vídeo deste computador não passou no teste, e o complemento não foi instalado. "
    "Tudo continua funcionando no processador. Atualizar o driver da placa pode resolver."
)
# Modelo ONNX mínimo, só para o teste: y = x * x, em [1, 3, 64, 64].
_TEST_MODEL = base64.b64decode(
    "CAg6UQoOCgF4CgF4EgF5IgNNdWwSBXByb3ZhWhsKAXgSFgoUCAESEAoCCAEKAggDCgIIQAoCCEBi"
    "GwoBeRIWChQIARIQCgIIAQoCCAMKAghACgIIQEICEBE="
)
_TEST_SHAPE = (1, 3, 64, 64)
_PROVIDER = "DmlExecutionProvider"
_CHUNK = 1024 * 1024
_installing = threading.Lock()


class GpuError(Exception):
    """A placa não pôde ser usada. A mensagem pode ser mostrada ao usuário."""


# -- pasta ---------------------------------------------------------------------
def unsupported() -> str:
    """Por que o complemento não serve a este computador, ou vazio."""
    if sys.platform != "win32" or platform.machine().upper() not in ("AMD64", "X86_64"):
        return "O complemento da placa de vídeo só existe para o Windows de 64 bits (x64)."
    if sys.version_info[:2] != _PYTHON:
        return "O complemento da placa de vídeo exige o Python {}.{}.".format(*_PYTHON)
    return ""


def folder(models_dir: Path, env: Mapping[str, str] | None = None) -> Path:
    """Onde o complemento fica, a mesma pasta para todas as ferramentas. Não cria nada.

    Dentro do Featherbox, fica ao lado das pastas dos modelos. Fora dele, na pasta de modelos da
    ferramenta, a menos que o Featherbox já o tenha instalado.
    """
    models_dir = Path(models_dir)
    if models_dir.parent.name.casefold() == "models":
        return models_dir.parent / FOLDER
    env = os.environ if env is None else env
    local = Path(env.get("LOCALAPPDATA") or "")
    if local.is_absolute():
        app = local / "Featherbox" / "models" / FOLDER
        if is_complete(app, FILES):
            return app
    return models_dir / FOLDER


def locate(models_dir: Path) -> Path | None:
    """Pasta do complemento instalado, ou None. Confere só os tamanhos; o resto é no uso."""
    found = folder(models_dir)
    return found if not unsupported() and is_complete(found, FILES) else None


def bytes_on_disk(models_dir: Path) -> int:
    """O que há para apagar: o complemento ou a parte já baixada."""
    where = folder(models_dir)
    if where.is_dir():
        return max(1, downloaded_bytes(where, FILES))
    return downloaded_bytes(_partial(where), (WHEEL,))


def remove(models_dir: Path) -> None:
    """Apaga o complemento para todas as ferramentas. Levanta OSError se ele estiver em uso."""
    where = folder(models_dir)
    trash = where.with_name(f"{where.name}.removido")
    shutil.rmtree(trash, ignore_errors=True)
    if where.is_dir():
        where.replace(trash)  # tudo ou nada: com um arquivo em uso, o Windows recusa
        shutil.rmtree(trash, ignore_errors=True)
    shutil.rmtree(_partial(where), ignore_errors=True)


def _partial(where: Path) -> Path:
    return where.with_name(f"{where.name}.parcial")


# -- instalação ----------------------------------------------------------------
def install(
    models_dir: Path,
    progress: Progress,
    cancel: threading.Event,
    *,
    test: Callable[..., None] | None = None,
) -> Path:
    """Baixa, confere, testa na placa e só então instala. Bloqueia. Mostre ``NOTICE`` antes.

    Levanta ``ModelError``. Se a placa não passar no teste, nada fica no disco.
    """
    problem = unsupported()
    if problem:
        raise ModelError(problem)
    if not _installing.acquire(blocking=False):
        raise ModelError("O complemento já está sendo baixado em outra ferramenta. Aguarde.")
    try:
        where = folder(models_dir)
        if is_complete(where, FILES) and not _damaged(where):
            return where
        return _install(where, progress, cancel, test or probe)
    finally:
        _installing.release()


def _install(where: Path, progress: Progress, cancel: threading.Event, test: Any) -> Path:
    partial = _partial(where)
    fetch(partial, [(URL, WHEEL)], progress, cancel)
    ready = partial / "pronto"
    try:
        progress.stage = "Extraindo o complemento…"
        shutil.rmtree(ready, ignore_errors=True)
        _extract(partial / WHEEL.name, ready, cancel)
        progress.stage = "Testando a placa de vídeo…"
        try:
            run_process(test, ready, cancel=cancel, name="teste da placa de vídeo")
        except ProcessCancelled:
            raise DownloadCancelled("Instalação interrompida.") from None
        except ProcessError:
            shutil.rmtree(partial, ignore_errors=True)
            raise ModelError(NO_HARDWARE) from None
        if where.is_dir():
            shutil.rmtree(where)  # incompleto ou alterado
        _move(ready, where)
    except (zipfile.BadZipFile, KeyError) as error:
        shutil.rmtree(partial, ignore_errors=True)
        raise ModelError("O pacote baixado não tem o conteúdo esperado. Baixe de novo.") from error
    except OSError as error:
        reason = error.strerror or type(error).__name__
        raise ModelError(f"Não foi possível instalar o complemento: {reason}.") from error
    shutil.rmtree(partial, ignore_errors=True)
    return where


def _extract(package: Path, target: Path, cancel: threading.Event) -> None:
    check_space(target.parent, sum(file.size for file in FILES))
    with zipfile.ZipFile(package) as archive:
        for file in FILES:  # os nomes são os da lista, nunca os do pacote
            path = target / file.name
            path.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(file.name) as source, path.open("wb") as copy:
                while block := source.read(_CHUNK):
                    if cancel.is_set():
                        raise DownloadCancelled("Instalação interrompida.")
                    digest.update(block)
                    copy.write(block)
            if digest.hexdigest() != file.sha256:
                raise KeyError(file.name)


def _move(source: Path, target: Path) -> None:
    """O antivírus pode segurar uma DLL recém-criada por alguns instantes."""
    for wait in (0.2, 0.5, 1.0, 2.0, 0):
        try:
            source.replace(target)
            return
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)


# -- no processo separado --------------------------------------------------------
def _damaged(where: Path) -> bool:
    """Se há arquivo alterado, faltando ou a mais: um .py estranho na pasta seria executado."""
    try:
        found = {p.relative_to(where).as_posix() for p in where.rglob("*") if not p.is_dir()}
        if found != {file.name for file in FILES}:
            return True
        for file in FILES:
            with (where / file.name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != file.sha256:
                    return True
    except OSError:
        return True
    return False


def activate(where: Path) -> None:
    """Faz ``import onnxruntime``, neste processo, trazer o do complemento. Não tem volta.

    Chame só no processo separado, antes de qualquer uso do onnxruntime.
    """
    problem = unsupported()
    if problem:
        raise GpuError(problem)
    if "onnxruntime" in sys.modules:
        raise GpuError("O onnxruntime comum já está em uso neste processo.")
    if _damaged(where):
        raise GpuError("O complemento da placa de vídeo está incompleto ou foi alterado.")
    sys.dont_write_bytecode = True  # nada é escrito na pasta conferida
    sys.path.insert(0, str(where))


def open_session(where: Path, model: Path | bytes) -> InferenceSession:
    """Abre o modelo na placa de vídeo mais rápida, com o complemento da pasta ``where``.

    O que a placa não souber fazer roda no processador. Se ela não servir, levanta ``GpuError``,
    nunca troca pela CPU em silêncio: quem chama refaz tudo em outro processo.
    """
    activate(where)
    try:
        import onnxruntime

        onnxruntime.disable_telemetry_events()  # a do DirectML não tem como desligar
        options = onnxruntime.SessionOptions()
        options.enable_cpu_mem_arena = False
        options.log_severity_level = 3  # só erros
        # Exigências do DirectML.
        options.enable_mem_pattern = False
        options.execution_mode = onnxruntime.ExecutionMode.ORT_SEQUENTIAL
        choice = {"performance_preference": "high_performance", "device_filter": "gpu"}
        session = onnxruntime.InferenceSession(
            model if isinstance(model, bytes) else str(model),
            sess_options=options,
            providers=[(_PROVIDER, choice), "CPUExecutionProvider"],
            enable_fallback=0,  # sem isto, uma falha viraria CPU sem aviso
        )
        used = session.get_providers()[0]
    except Exception as error:  # os do onnxruntime só têm Exception em comum e citam o caminho
        message = f"A placa de vídeo não pôde ser usada ({type(error).__name__})."
        raise GpuError(message) from None
    if used != _PROVIDER:
        raise GpuError("A placa de vídeo não foi usada.")
    return session


def probe(queue: Any, where: Path) -> None:
    """Alvo de ``run_process``: uma conta de verdade na placa."""
    from .inference import limit_memory

    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    limit_memory(MEMORY_LIMIT)
    try:
        session = open_session(where, _TEST_MODEL)
        import numpy as np

        data = np.linspace(-2, 2, int(np.prod(_TEST_SHAPE)), dtype=np.float32).reshape(_TEST_SHAPE)
        answer = session.run(None, {"x": data})[0]
        if not np.allclose(answer, data * data, atol=1e-3):
            raise GpuError("A placa de vídeo errou a conta do teste.")
    except Exception as error:  # qualquer falha quer dizer que não dá para usar
        queue.put(("error", type(error).__name__))
        return
    queue.put(("done", None))


# -- uso -------------------------------------------------------------------------
def with_fallback[T](
    attempt: Callable[[Path | None], T],
    gpu: Path | None,
    *,
    before_retry: Callable[[], None] | None = None,
) -> tuple[T, tuple[str, ...]]:
    """Chama ``attempt(gpu)``; se o processo falhar, ``attempt(None)`` refaz no processador.

    ``attempt`` usa ``run_process`` e refaz o trabalho inteiro a cada chamada. Um cancelamento
    nunca é repetido. Devolve o resultado e o aviso de que foi refeito.
    """
    if gpu is None:
        return attempt(None), ()
    try:
        return attempt(gpu), ()
    except ProcessCancelled:
        raise
    except ProcessError:
        pass
    if before_retry is not None:
        before_retry()
    return attempt(None), (FELL_BACK,)
