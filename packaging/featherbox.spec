# PyInstaller (pasta única, sem console). Rode por scripts/build.ps1.
# Ferramentas novas entram sozinhas: tudo em featherbox/tools é coletado.
import json
import os
import re
import sys
from importlib.metadata import distributions
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
TOOLS = ROOT / "featherbox" / "tools"
KIT = ROOT / "featherbox_kit"
SKIP_PARTS = {"tests", "__pycache__"}
SKIP_NAMES = {"requirements.txt", "README.md"}

# Do kit vão a tabela de dependências e os avisos de licença (LICENCAS.md).
datas = []
for file in [*TOOLS.rglob("*"), *KIT.rglob("*")]:
    relative = file.relative_to(ROOT)
    if (
        file.is_file()
        and not SKIP_PARTS & set(relative.parts)
        and file.suffix not in (".py", ".pyc")
        and file.name not in SKIP_NAMES
    ):
        datas.append((str(file), str(relative.parent)))

# Extensão vss baixada por scripts/baixar_vss.py.
for file in (ROOT / "vendor" / "duckdb_extensions").rglob("*.duckdb_extension"):
    datas.append((str(file), str(file.parent.relative_to(ROOT))))

datas += collect_data_files("qt_material")
datas += copy_metadata("apscheduler")
# OCR: as configurações e os modelos PP-OCR ficam dentro do pacote.
datas += collect_data_files("rapidocr")
# Análise de links: a lista de sufixos (.tld_set_snapshot) e as tabelas do Unicode.
datas += collect_data_files("tldextract")
datas += collect_data_files("confusable_homoglyphs")

hiddenimports = collect_submodules("featherbox", filter=lambda name: ".tests" not in name)
# Os apelidos em featherbox/ui e a carga sob demanda escondem o kit da análise.
hiddenimports += collect_submodules("featherbox_kit")
# O RapidOCR importa partes por nome; só o motor ONNX Runtime é usado.
UNUSED_ENGINES = ("openvino", "paddle", "pytorch", "tensorrt", "mnn")
hiddenimports += collect_submodules(
    "rapidocr",
    filter=lambda name: not any(f".inference_engine.{engine}" in name for engine in UNUSED_ENGINES),
)

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=[
        "tkinter",
        "pytest",
        "pytestqt",
        "_pytest",
        "ruff",
        "pip_audit",
        "PyInstaller",
        # Software proprietário da NVIDIA: nunca é distribuído (a GPU é instalação do usuário).
        "nvidia",
        # Só para converter ou baixar modelos; o app usa arquivos locais com hash fixo.
        "torch",
        "transformers",
        "huggingface_hub",
        "hf_xet",
        "httpx2",
        "httpcore2",
        "fsspec",
        # Linha de comando do httpx e o que só ela usa.
        "httpx._main",
        "click",
        "rich",
        "pygments",
        # Ferramentas do venv de desenvolvimento que entrariam por importações opcionais.
        "setuptools",
        "pkg_resources",
        "_distutils_hack",
        "tomli",
        "defusedxml",
        # Motores do RapidOCR que não são usados.
        *(f"rapidocr.inference_engine.{engine}" for engine in UNUSED_ENGINES),
    ],
    noarchive=False,
)


# Nunca distribuir: a cuDNN que vem no wheel do ctranslate2 e qualquer outra biblioteca NVIDIA.
NVIDIA = re.compile(
    r"(^|/)(nvidia[^/]*/|(lib)?(cudnn|cublas|cublaslt|cudart|cufft|curand|cusolver|cusparse"
    r"|nvcuda|nvrtc|nvblas|nvjpeg|nvtoolsext|tensorrt)[^/]*\.(dll|pyd)$)",
    re.IGNORECASE,
)
UNUSED = (
    # Renderização OpenGL por software e teclado virtual (GPL) não são usados por QtWidgets.
    "opengl32sw.dll",
    "qtvirtualkeyboard",
    "Qt6VirtualKeyboard",
    "Qt6Quick",
    "Qt6Qml",
    "Qt6Pdf.dll",
    "plugins/imageformats/qpdf",
    # O app usa o TLS do Python; este plugin do Qt puxaria um OpenSSL qualquer do computador.
    "plugins/tls/qopensslbackend",
    "libcrypto-3-x64.dll",
    "libssl-3-x64.dll",
    # FFmpeg (LGPL) embutido no OpenCV: só serve para vídeo no cv2, que o OCR não usa.
    "opencv_videoio_ffmpeg",
    # Fontes de exemplo do ReportLab (uma delas é GPL). O app usa as fontes do Windows.
    "reportlab/fonts/",
    "rapidocr/inference_engine/",
    # Classificador de linhas invertidas: o OCR roda com ele desligado.
    "ch_ppocr_mobile_v2.0_cls",
    # Compilados soltos entre os dados de um pacote: levariam o caminho da pasta de quem gera.
    "__pycache__/",
    # Runtime C universal: já faz parte do Windows 10 e 11.
    "api-ms-win-",
    "ucrtbase.dll",
)


def keep(entry) -> bool:
    name = entry[0].replace("\\", "/")
    if NVIDIA.search(name):
        return False
    # Só o documento de descoberta do Drive v3 (o pacote traz centenas de APIs).
    if "googleapiclient/discovery_cache/documents/" in name:
        return name.endswith("/drive.v3.json")
    if "PySide6/translations/" in name:
        return name.endswith(("_pt_BR.qm", "_pt.qm"))
    return not any(part in name for part in UNUSED)


a.datas = [entry for entry in a.datas if keep(entry)]
a.binaries = [entry for entry in a.binaries if keep(entry)]

# Binários só podem vir do projeto, do Python em uso ou do Windows. Sem isto, uma DLL de outro
# programa presente no PATH entraria no pacote com origem e licença desconhecidas.
ALLOWED = [
    Path(folder).resolve()
    for folder in (ROOT, sys.prefix, sys.base_prefix, os.environ.get("SystemRoot", r"C:\Windows"))
]
stray = sorted(
    source
    for _, source, kind in a.binaries
    if kind in ("BINARY", "EXTENSION")
    and not any(Path(source).resolve().is_relative_to(folder) for folder in ALLOWED)
)
if stray:
    listing = chr(10).join(stray)
    raise SystemExit(f"DLLs de fora do projeto (rode por scripts/build.ps1): {listing}")


def bundled_distributions() -> list[str]:
    """Pacotes Python que realmente entraram: scripts/gerar_avisos.py confere as licenças."""

    def normalized(path) -> str:
        return os.path.normcase(os.path.normpath(str(path)))

    owner = {
        normalized(dist.locate_file(file)): dist.metadata["Name"]
        for dist in distributions()
        for file in dist.files or []
    }
    sources = (normalized(entry[1]) for entry in [*a.pure, *a.binaries, *a.datas])
    return sorted({owner[source] for source in sources if source in owner}, key=str.lower)


(ROOT / "build").mkdir(exist_ok=True)
(ROOT / "build" / "distribuicoes.json").write_text(json.dumps(bundled_distributions()), "utf-8")

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Featherbox",
    console=False,
    upx=False,
    icon=str(ROOT / "packaging" / "featherbox.ico"),
)
COLLECT(exe, a.binaries, a.datas, name="Featherbox", upx=False)
