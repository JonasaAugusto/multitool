"""Gera o THIRD-PARTY-NOTICES.md e junta os textos de licença ao executável.

    python scripts/gerar_avisos.py                    # reescreve o THIRD-PARTY-NOTICES.md
    python scripts/gerar_avisos.py --pacote dist/...  # copia avisos e licenças para o pacote

As versões vêm do lock (requirements.txt) e as licenças dos metadados dos pacotes instalados.
No modo pacote, build/distribuicoes.json (gravado pelo .spec) diz o que realmente entrou: o build
falha se entrar algo fora do lock, sem texto de licença ou que não pode ser distribuído.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from importlib.metadata import Distribution, distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements.txt"
NOTICES = ROOT / "THIRD-PARTY-NOTICES.md"
TEXTS = ROOT / "packaging" / "licencas"
BUNDLED = ROOT / "build" / "distribuicoes.json"

# No lock, mas fora do executável (nada os importa ou o .spec os exclui).
NOT_IN_EXECUTABLE = frozenset(
    "click flatbuffers fsspec hf-xet httpcore2 httpx2 huggingface-hub packaging "
    "proto-plus pycparser six".split()
)
# Vai no executável sem estar no lock de execução: bootloader e ganchos do empacotador.
BUILD_ONLY = ("pyinstaller",)

_QT = "LGPL-3.0-only (o wheel também é oferecido sob GPL ou comercial; aqui vale a LGPL)"
# Só onde os metadados não trazem um identificador curto e inequívoco.
OVERRIDES = {
    "colorama": "BSD-3-Clause",
    "duckdb": "MIT",
    "jinja2": "BSD-3-Clause",
    "loguru": "MIT",
    "markdown-it-py": "MIT",
    "mdurl": "MIT",
    "omegaconf": "BSD-3-Clause",
    "pyasn1-modules": "BSD-2-Clause",
    "pyinstaller": "GPL-2.0-or-later com exceção que libera o executável gerado",
    "pypdfium2": "BSD-3-Clause OR Apache-2.0 (o PDFium e suas dependências: ver textos)",
    "pyside6-essentials": _QT,
    "reportlab": "BSD-3-Clause",
    "segno": "BSD-3-Clause",
    "shiboken6": _QT,
    "tinytag": "MIT",
    "tokenizers": "Apache-2.0",
    "tomli-w": "MIT",
}
SPELLING = {
    "Apache 2.0": "Apache-2.0",
    "Apache Software License": "Apache-2.0",
    "MIT License": "MIT",
    "MIT license": "MIT",
    "3-Clause BSD License": "BSD-3-Clause",
    "BSD 3-Clause OR Apache-2.0": "BSD-3-Clause OR Apache-2.0",
}
# Mencionam GPL, mas são distribuíveis num projeto MIT pelo motivo descrito na própria licença.
GPL_ACCEPTED = frozenset(("pyinstaller", "pyside6-essentials", "shiboken6"))
_GPL = re.compile(r"(?<![L])GPL")
# Pacotes cujo wheel não traz o texto da licença.
FALLBACK_TEXT = {
    "ctranslate2": "CTranslate2-LICENSE.txt",
    "sentencepiece": "Apache-2.0.txt",
    "tokenizers": "Apache-2.0.txt",
}
_LICENSE_NAME = re.compile(r"(?i)(licen[cs]e|copying|notice)")
FORBIDDEN_FILES = re.compile(r"(?i)(cudnn|cublas|nvidia|ffmpeg|virtualkeyboard|darkgarden)")


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked() -> dict[str, str]:
    """{pacote: versão} do lock de execução."""
    found = re.findall(r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)", LOCK.read_text("utf-8"), re.MULTILINE)
    return {normalize(name): version for name, version in found}


def license_of(name: str, dist: Distribution) -> str:
    if name in OVERRIDES:
        return OVERRIDES[name]
    metadata = dist.metadata
    text = (metadata.get("License-Expression") or metadata.get("License") or "").strip()
    if not text or "\n" in text or len(text) > 60:
        raise SystemExit(f"{name}: licença sem identificação clara; confira e ponha em OVERRIDES.")
    return SPELLING.get(text, text)


def licenses() -> dict[str, tuple[str, str]]:
    """{pacote: (versão, licença)} de tudo que o lock instala, mais o empacotador."""
    result = {}
    for name, version in sorted({**locked(), **{n: "" for n in BUILD_ONLY}}.items()):
        dist = distribution(name)
        if version and dist.version != version:
            raise SystemExit(f"{name}: instalado {dist.version}, lock {version}. Rode setup.ps1.")
        found = license_of(name, dist)
        if ("AGPL" in found or _GPL.search(found)) and name not in GPL_ACCEPTED:
            raise SystemExit(f"{name}: licença {found} é incompatível com este projeto.")
        result[name] = (dist.version, found)
    return result


def render() -> str:
    rows = []
    for name, (version, found) in licenses().items():
        shipped = "não" if name in NOT_IN_EXECUTABLE else "sim"
        link = f"https://pypi.org/project/{name}/{version}/"
        rows.append(f"| [{name}]({link}) | {version} | {found} | {shipped} |")
    return TEMPLATE.replace("{TABELA}", "\n".join(rows))


TEMPLATE = """\
# Avisos de terceiros

<!-- Gerado por scripts/gerar_avisos.py. Não edite à mão. -->

O código do Featherbox é MIT ([LICENSE](LICENSE)). Os componentes abaixo mantêm as próprias
licenças e os direitos de seus autores. No executável, os textos completos ficam na pasta
`licencas/`. Nada aqui é distribuído sob GPL sem exceção ou alternativa, nem sob AGPL.

## Pacotes Python

"No executável" indica o que vai em `dist\\Featherbox`; os demais só são instalados no ambiente
Python a partir do lock.

| Pacote | Versão | Licença | No executável |
|---|---|---|---|
{TABELA}

## Componentes nativos e dados que vão no executável

| Componente | Vem de | Licença |
|---|---|---|
| Qt 6 e Qt for Python (DLLs em `_internal\\PySide6` e `_internal\\shiboken6`) | pyside6-essentials, shiboken6 | LGPL-3.0; o Qt inclui [código de terceiros](https://doc.qt.io/qt-6/licenses-used-in-qt.html) sob licenças permissivas |
| GEOS 3.14.1 (DLLs em `_internal\\Shapely.libs`) | shapely | LGPL-2.1 |
| CPython 3.12, com OpenSSL (Apache-2.0), libffi, bzip2, XZ, zlib, Expat e mpdecimal | python.org | PSF-2.0 e as indicadas |
| Runtime do Visual C++ | python.org, Windows e wheels | termos de redistribuição da Microsoft |
| DuckDB e extensão vss (inclui USearch, Apache-2.0) | duckdb, extensions.duckdb.org | MIT |
| OpenBLAS e LAPACK; runtime do GCC (GPL-3.0 **com a GCC Runtime Library Exception**) | numpy | BSD-3-Clause e as indicadas |
| OpenCV com libjpeg-turbo, libpng, libtiff, libwebp, OpenJPEG, zlib, Protobuf, FlatBuffers, QUIRC e outras | opencv-python-headless | Apache-2.0 e permissivas (`LICENSE-3RD-PARTY.txt`) |
| Intel IPP ICV (no OpenCV), oneMKL (no CTranslate2) e OpenMP (`libiomp5md.dll`) | opencv-python-headless, ctranslate2 | **Intel Simplified Software License**: proprietária, redistribuível sem modificação, sem engenharia reversa desses componentes |
| oneDNN (no CTranslate2) | ctranslate2 | Apache-2.0 |
| ONNX Runtime e dependências | onnxruntime | MIT e as de `ThirdPartyNotices.txt` |
| PDFium e dependências | pypdfium2 | BSD-3-Clause, Apache-2.0 e as incluídas |
| FreeType (usado sob a FTL), HarfBuzz, libjpeg-turbo, libtiff, libwebp, libavif, Little CMS e outras | pillow | permissivas (`LICENSE` do Pillow) |
| Modelos PP-OCRv6 (PaddleOCR) | rapidocr | Apache-2.0 |
| Fontes Roboto e ícones do tema Material | qt-material | Apache-2.0 e BSD-2-Clause |
| Public Suffix List (cópia de 2025-04-07) | tldextract | MPL-2.0 |
| Tabelas de escritas e de caracteres parecidos do Unicode | confusable-homoglyphs | Unicode-3.0 |
| Fonte Noto Sans Regular, © 2022 The Noto Project Authors ([origem](https://github.com/notofonts/latin-greek-cyrillic)) | ferramenta queimar_legenda | SIL OFL 1.1 |
| Bootloader do PyInstaller | pyinstaller | GPL-2.0 com exceção para o programa empacotado |

## Instalador

O `Featherbox-Setup.exe` e o `Desinstalar.exe` levam o carregador e módulos do NSIS 3.13, sem
modificação. O texto completo está em `licencas\\comuns\\NSIS-COPYING.txt`.

| Componente | Vem de | Licença |
|---|---|---|
| Carregador, módulos System, nsExec e nsDialogs e tela padrão | [NSIS](https://nsis.sourceforge.io) | zlib/libpng |
| Módulo de compressão LZMA | NSIS (Igor Pavlov e Amir Szekely) | CPL-1.0, com exceção que libera o programa ligado a ele |

## Obrigações LGPL

Atingem o **Qt / Qt for Python** (LGPL-3.0) e a **GEOS** (LGPL-2.1).

O que o executável gerado por `scripts/build.ps1` já cumpre:

- as bibliotecas são DLLs e módulos separados, em pasta única, e podem ser trocados por versões
  modificadas compatíveis (as DLLs da GEOS precisam manter o nome do arquivo);
- o código do Featherbox e o script de build são abertos, então dá para refazer o executável com
  outra versão dessas bibliotecas, e nada na licença MIT restringe modificar ou depurar;
- este aviso e os textos da LGPL-3.0, GPL-3.0 e LGPL-2.1 acompanham o programa em `licencas\\`.

O código-fonte correspondente acompanha cada versão publicada, na mesma página do instalador. Quem
distribuir o executável por outro caminho precisa oferecê-lo também. `scripts/fontes.py` baixa os
arquivos com SHA-256 fixo e recusa o pacote que tiver uma biblioteca destas sem fonte na lista.
O Featherbox não modifica nenhuma delas. Origem:

- Qt 6.12.0 (qtbase, qtsvg, qtimageformats, qttools e qttranslations): <https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/>
- Qt for Python 6.12.0: <https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/>
- GEOS 3.14.1, a que o shapely 2.2.0 compila: <https://download.osgeo.org/geos/geos-3.14.1.tar.bz2>

Publicar apenas o código-fonte deste repositório não distribui nenhuma dessas bibliotecas.

## Outras obrigações

- **MPL-2.0** (certifi, tqdm): copyleft por arquivo; os arquivos não são modificados e o
  código-fonte está nas páginas do PyPI acima.
- **Public Suffix List** (MPL-2.0): vai no tldextract, sem modificação. O próprio arquivo é o
  código-fonte; a origem é <https://publicsuffix.org/list/public_suffix_list.dat>.
- **Unicode-3.0**: as tabelas `Scripts.txt` e `confusables.txt` vão no confusable-homoglyphs,
  convertidas para JSON por ele. O aviso de direitos está em `licencas\\comuns\\Unicode-3.0.txt`.
- **SIL OFL 1.1** (Noto Sans): a fonte não pode ser vendida sozinha, só junto com um programa, e
  sempre acompanha o texto da licença. Ele vai ao lado dela, em `fontes\\OFL.txt`, no executável e
  na exportação da ferramenta.
- **Apache-2.0**: os arquivos `NOTICE` existentes são copiados junto com as licenças.

## Modelos baixados a pedido do usuário

Nenhum destes modelos acompanha o app, nem no executável nem na exportação de uma ferramenta: cada
um só é baixado quando o usuário pede. A licença é a que o autor deu aos pesos. Nas conversões de
terceiros, quem converteu só mudou o formato do arquivo.

| Modelo | Autor | Licença dos pesos | Origem e revisão | Usado por |
|---|---|---|---|---|
| Whisper large-v3 | OpenAI | MIT no [repositório do autor](https://github.com/openai/whisper); a página da OpenAI no Hugging Face indica Apache-2.0 | conversão de terceiro para CTranslate2: [Systran/faster-whisper-large-v3](https://huggingface.co/Systran/faster-whisper-large-v3/tree/edaa852ec7e145841d8ffdb056a99866b5f0a478) @ `edaa852e` | transcricao, ata_reuniao, interview_simulator |
| multilingual-e5-small | Liang Wang e outros (intfloat) | MIT | do autor: [intfloat/multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3) @ `614241f6` | busca inteligente |
| Real-ESRGAN `realesr-general-x4v3` | Xintao Wang ([Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN)) | BSD-3-Clause | conversão de terceiro para ONNX: [Heliosoph/realesrgan-onnx](https://huggingface.co/Heliosoph/realesrgan-onnx/tree/488e5dda07333179f229a6205d92135eea4c25e9) @ `488e5dda` | ampliar_imagem |
| Real-ESRGAN `RealESRGAN_x4plus` | Xintao Wang ([Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN)) | BSD-3-Clause | conversão de terceiro para ONNX: [SceneWorks/real-esrgan-onnx](https://huggingface.co/SceneWorks/real-esrgan-onnx/tree/09f741bac80a246b407da3ee902bf5f3291b602f) @ `09f741ba` | ampliar_imagem |
| DPDFNet `dpdfnet2_48khz_hr` | Ceva: Rika, Sapir e Gus ([DPDFNet](https://github.com/ceva-ip/DPDFNet)) | Apache-2.0 | do autor: [Ceva-IP/DPDFNet](https://huggingface.co/Ceva-IP/DPDFNet/tree/dd6818d00f50c836fed43a6243ebe49116de5964) @ `dd6818d0` | reduzir_ruido |
| Silero VAD 6.2.3 (`silero_vad_16k_op15.onnx`) | Silero Team ([silero-vad](https://github.com/snakers4/silero-vad)) | MIT | do autor, já em ONNX: [snakers4/silero-vad](https://github.com/snakers4/silero-vad/tree/5cd7945676eb32225748052e2e6a0580e4686a08/src/silero_vad/data) @ `5cd79456` | interview_simulator |
| U²-Net (`u2net.onnx`) | Xuebin Qin e outros ([U-2-Net](https://github.com/xuebinqin/U-2-Net)) | Apache-2.0, segundo [resposta do autor](https://github.com/xuebinqin/U-2-Net/issues/208) | conversão de terceiro para ONNX: [danielgatis/rembg](https://github.com/danielgatis/rembg/releases/tag/v0.0.0) (MIT), release `v0.0.0` | image_batch |
| U²-Net-p (`u2netp.onnx`) | Xuebin Qin e outros ([U-2-Net](https://github.com/xuebinqin/U-2-Net)) | Apache-2.0, segundo [resposta do autor](https://github.com/xuebinqin/U-2-Net/issues/208) | conversão de terceiro para ONNX: [danielgatis/rembg](https://github.com/danielgatis/rembg/releases/tag/v0.0.0) (MIT), release `v0.0.0` | image_batch |

**U²-Net**: o autor diz que códigos e modelos seguem a licença do repositório e recomenda conferir
também a do conjunto de treino, o [DUTS](http://saliencydetection.net/duts/). A página do DUTS não
indica uma licença e reserva os direitos sobre as anotações. O rembg aponta o repositório do autor
como fonte, mas a igualdade entre os pesos convertidos e os originais não foi conferida.

## Vocabulários baixados a pedido do usuário

Servem só para contar tokens. Também não acompanham o app.

| Vocabulário | Autor | Licença | Origem e revisão | Usado por |
|---|---|---|---|---|
| DeepSeek V4 (`tokenizer.json`) | DeepSeek | MIT | do autor: [deepseek-ai/DeepSeek-V4.1-Flash-1214](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/tree/1589ebaad349c28fa53ee02584ff0b48c1728522) @ `1589ebaa` | tokens_custo |
| o200k_base (`tokenizer.json`) | OpenAI ([tiktoken](https://github.com/openai/tiktoken)) | MIT | conversão de terceiro: [Xenova/gpt-4o](https://huggingface.co/Xenova/gpt-4o/tree/7956d98f2a83b2751a98ea7136fdf7fe6cf54e69) @ `7956d98f` | tokens_custo |

## O que não é distribuído

- Bibliotecas **NVIDIA**: a `cudnn64_9.dll` presente no wheel do CTranslate2 e qualquer outra são
  excluídas do executável. O cuBLAS só é baixado se o usuário pedir e aceitar a licença da NVIDIA.
- **DirectML**, da Microsoft: o complemento da placa de vídeo (`onnxruntime-directml` 1.24.4, com a
  `DirectML.dll`) só é baixado do PyPI se o usuário pedir, depois do aviso sobre os termos da
  Microsoft e a coleta de dados que eles descrevem. O ONNX Runtime é MIT; o DirectML é proprietário
  ([termos](https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4/License)). Usado por
  ampliar_imagem e image_batch.
- **FFmpeg**: a DLL (LGPL) embutida no OpenCV é excluída. Para áudio e vídeo o app chama o ffmpeg
  que o próprio usuário instalou; ele não acompanha o app.
- Teclado virtual do Qt (GPL) e as fontes de exemplo do ReportLab.
- Modelos e vocabulários das seções anteriores: são baixados pelo usuário.

PySide6-Fluent-Widgets (GPLv3) e PyMuPDF (AGPL) não são usados.
"""


def _license_files(dist: Distribution) -> list[tuple[str, Path]]:
    """(caminho relativo no pacote de licenças, arquivo de origem)."""
    found = []
    for file in dist.files or []:
        path = file.as_posix()
        if file.suffix in (".py", ".pyc", ".pyi") or "/fonts/" in path or "/spark/" in path:
            continue
        if ".dist-info/licenses/" in path:
            relative = path.split(".dist-info/licenses/", 1)[1]
        elif _LICENSE_NAME.search(file.name):
            relative = file.name
        else:
            continue
        found.append((relative, Path(dist.locate_file(file))))
    return found


def package(destination: Path) -> int:
    """Copia avisos e textos para o pacote e confere o que foi empacotado."""
    if not (destination / "Featherbox.exe").is_file():
        raise SystemExit(f"{destination} não parece o pacote gerado.")
    shipped = sorted(normalize(name) for name in json.loads(BUNDLED.read_text("utf-8")))
    known = licenses()
    unexpected = [n for n in shipped if n not in known or n in NOT_IN_EXECUTABLE]
    if unexpected:
        raise SystemExit(
            f"Entrou no executável sem constar nos avisos: {', '.join(unexpected)}. "
            "Exclua no .spec ou atualize scripts/gerar_avisos.py."
        )
    forbidden = [
        str(p.relative_to(destination))
        for p in destination.rglob("*")
        if FORBIDDEN_FILES.search(p.name) and "licencas" not in p.parts
    ]
    if forbidden:
        raise SystemExit(f"Arquivos que não podem ser distribuídos: {', '.join(forbidden)}")

    folder = destination / "licencas"
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(TEXTS, folder / "comuns")
    shutil.copy2(Path(sys.base_prefix) / "LICENSE.txt", folder / "Python-LICENSE.txt")
    for name in shipped:
        dist = distribution(name)
        target = folder / f"{name}-{dist.version}"
        files = _license_files(dist)
        if not files:
            if name not in FALLBACK_TEXT:
                raise SystemExit(f"{name}: nenhum texto de licença encontrado.")
            files = [(FALLBACK_TEXT[name], TEXTS / FALLBACK_TEXT[name])]
        for relative, source in files:
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target / relative)
    shutil.copy2(ROOT / "LICENSE", destination / "LICENSE.txt")
    shutil.copy2(NOTICES, destination / NOTICES.name)
    print(f"Licenças de {len(shipped)} pacotes copiadas para {folder}")
    return len(shipped)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pacote", type=Path, help="pasta do executável gerado")
    args = parser.parse_args()
    if args.pacote:
        if NOTICES.read_text("utf-8") != render():
            raise SystemExit("THIRD-PARTY-NOTICES.md desatualizado: rode scripts/gerar_avisos.py.")
        package(args.pacote.resolve())
    else:
        NOTICES.write_text(render(), "utf-8", newline="\n")
        print(f"{NOTICES.name} gerado.")


if __name__ == "__main__":
    main()
