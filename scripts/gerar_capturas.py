"""Gera docs/imagens: telas do app com dados inventados, nos temas claro e escuro. Só Windows.

    python scripts/gerar_capturas.py [--saida PASTA]

O app abre em outra área de trabalho do Windows (veja executavel.py), com um perfil novo em pasta
temporária: nada aparece na tela, e nenhum dado seu é lido. Tudo o que as imagens mostram está
escrito neste arquivo. A resposta da IA também: nada é enviado.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
import traceback
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
MODES = {"light": "claro", "dark": "escuro"}
MAX_BYTES = 300 * 1024
SIZE = (1280, 800)

# -- dados inventados ----------------------------------------------------------
MASTER = "mestra-inventada-para-captura"
VAULT = (
    ("Banco Exemplo", "ana.ficticia", "https://banco.exemplo.test", "Conta conjunta inventada"),
    ("E-mail de teste", "ana@exemplo.test", "https://email.exemplo.test", ""),
    ("Loja Inventada", "ana.ficticia", "https://loja.exemplo.test", "Trocar a senha em março"),
    ("Streaming Fictício", "familia-ficticia", "https://videos.exemplo.test", ""),
)
VAULT_PASSWORD = "inventada-9X!coral-lua"
ORDERS = """[
  {"pedido": 1041, "cliente": "Ana Fictícia", "cidade": "São Paulo", "total": 89.9, "pago": true},
  {"pedido": 1042, "cliente": "Bruno Inventado", "cidade": "Maceió", "total": 42.5, "pago": false}
]"""
# Assinado com SECRET; vence em 2030.
SECRET = "segredo-inventado-com-mais-de-32-letras"
CLAIMS = {
    "iss": "https://login.exemplo.test",
    "sub": "ana.ficticia",
    "papel": "editora",
    "iat": 1798761600,
    "exp": 1893456000,
}
NOW = 1798800000.0  # 2027-01-01 10:40 UTC: o relógio parado mantém as imagens iguais
RECEIPT = (
    ("Pedido 1041 - Loja Inventada", 30),
    ("Cliente: Ana Fictícia", 24),
    ("Cartão: 0000 1111 2222 3333", 24),
    ("Total: R$ 89,90", 24),
)
MEETING = """[00:00:05] Ana: Bom dia. Hoje vamos fechar a data da feira de ciências.
[00:01:10] Bruno: O ginásio está livre no dia 14 de junho.
[00:02:30] Ana: Então fica decidido, a feira será no dia 14 de junho.
[00:04:15] Bruno: A Carla faz o cartaz até sexta.
[00:05:40] Bruno: Ainda falta saber quem empresta as mesas.
"""
MINUTES = {
    "resumo": "A turma marcou a feira de ciências e dividiu as primeiras tarefas.",
    "itens": [
        {
            "tipo": "decisao",
            "texto": "A feira será no dia 14 de junho",
            "trecho": "a feira será no dia 14 de junho",
            "fala": 3,
        },
        {
            "tipo": "tarefa",
            "texto": "Fazer o cartaz",
            "trecho": "A Carla faz o cartaz até sexta",
            "fala": 4,
            "responsavel": "Carla",
            "prazo": "sexta",
        },
        {
            "tipo": "pendencia",
            "texto": "Definir quem empresta as mesas",
            "trecho": "falta saber quem empresta as mesas",
            "fala": 5,
        },
    ],
}
FILES = ("IMG_0001.jpg", "IMG_0002.jpg", "IMG_0003.jpg", "IMG_0004.jpg", "Relatório final.pdf")
BEFORE = """def total(itens):
    soma = 0
    for item in itens:
        soma += item.preco
    return soma
"""
AFTER = """def total(itens, desconto=0):
    soma = sum(item.preco for item in itens)
    return soma * (1 - desconto)
"""
QUERY = "vídeo"


class FakeAI:
    async def chat(self, messages, **options):
        from featherbox_kit.ai import ChatResult, Usage

        text = json.dumps(MINUTES, ensure_ascii=False)
        return ChatResult(text, "deepseek-flash", "stop", Usage(900, 160, 1060))


# -- telas ---------------------------------------------------------------------
class Studio:
    """O app montado para as capturas, sem bandeja nem instância única."""

    def __init__(self, window, services, work: Path) -> None:
        self.window, self.services, self.work = window, services, work

    async def until(self, condition: Callable[[], object], what: str) -> None:
        for _ in range(600):
            if condition():
                await asyncio.sleep(0.2)
                return
            await asyncio.sleep(0.05)
        raise TimeoutError(what)

    async def show(self, widget) -> None:
        """Rola a tela até ``widget`` ficar no alto."""
        await asyncio.sleep(0.2)
        area = self.window.stack.currentWidget()
        area.verticalScrollBar().setValue(widget.mapTo(area.widget(), widget.rect().topLeft()).y())
        await asyncio.sleep(0.2)


async def home(studio: Studio) -> None:
    studio.window.open_home().search.setText(QUERY)


async def vault(studio: Studio) -> None:
    from featherbox.tools.cofre_senhas.logic import Entry, KdfParams, Vault

    data = studio.services.tool_context("cofre_senhas").data
    created = Vault(data, params=KdfParams(memory_kib=65_536, iterations=3, lanes=4))
    created.create(MASTER)
    for title, username, url, notes in VAULT:
        created.add(
            Entry(
                id="", title=title, username=username, password=VAULT_PASSWORD, url=url, notes=notes
            )
        )
    created.lock()
    page = studio.window.open_tool("cofre_senhas")
    page.password.setText(MASTER)
    page.unlock()
    await studio.until(lambda: page.list.count() == len(VAULT), "o cofre não abriu")
    page.list.setCurrentRow(0)


async def convert(studio: Studio) -> None:
    page = studio.window.open_tool("conversor_dados")
    page.input.setPlainText(ORDERS)
    page.convert()
    await studio.until(lambda: page.result, "a conversão não terminou")
    await studio.show(page.csv_hint)


async def jwt_token(studio: Studio) -> None:
    import jwt

    from featherbox.tools.leitor_jwt import logic, ui

    now = datetime.fromtimestamp(NOW, UTC)
    ui.time = SimpleNamespace(strftime=now.strftime)
    ui.logic = SimpleNamespace(**vars(logic))
    ui.logic.decode = partial(logic.decode, now=now)
    page = studio.window.open_tool("leitor_jwt")
    page.token.setPlainText(jwt.encode(CLAIMS, SECRET, algorithm="HS256"))
    page.read()


async def redaction(studio: Studio) -> None:
    from PIL import Image, ImageDraw, ImageFont

    from featherbox.tools.captura_tela.logic import Arrow, Rect, Redaction, Shape, Text

    picture = Image.new("RGB", (760, 300), "#f4f6fa")
    draw, y = ImageDraw.Draw(picture), 28
    for text, size in RECEIPT:
        draw.text((36, y), text, "#1d2733", ImageFont.truetype("segoeui.ttf", size))
        y += size + 30
    page = studio.window.open_tool("captura_tela")
    page._edit(picture)
    page.editor.add(Redaction(Rect(108, 134, 330, 38)))
    page.editor.add(Shape("retangulo", Rect(26, 196, 200, 50)))
    page.editor.add(Arrow(470, 222, 240, 222))
    page.editor.add(Text(484, 204, "valor certo"))
    await studio.show(page.result)


async def minutes(studio: Studio) -> None:
    page = studio.window.open_tool("ata_reuniao")
    page.paste.setPlainText(MEETING)
    page.use_pasted()
    page.people_box.setChecked(True)
    page.reviewed.setChecked(True)
    page.make_minutes()
    page.ai.send_now()
    await studio.until(lambda: not page.result_card.isHidden(), "a ata não ficou pronta")
    await studio.show(page.result_card)


async def rename(studio: Studio) -> None:
    folder = studio.work / "Fotos da feira"
    folder.mkdir()
    for name in FILES:
        (folder / name).write_bytes(b"inventado")
        os.utime(folder / name, (NOW, NOW))
    page = studio.window.open_tool("renomear_lote")
    page.add_paths([folder])
    await studio.until(lambda: page.names.used(), "os arquivos não foram lidos")
    page.find.setText("IMG_")
    page.replace.setText("Feira de ciências ")
    page.spaces.setCurrentIndex(page.spaces.findData("-"))
    page.fill_with_rules()
    try:
        await studio.until(page.rename_button.isEnabled, "a prévia não ficou pronta")
    except TimeoutError as error:
        reasons = {row.reason for row in page.plan.rows if row.reason} if page.plan else set()
        raise TimeoutError(" ".join([f"{error}.", *sorted(reasons)])) from None
    await studio.show(page.summary)


async def compare(studio: Studio) -> None:
    page = studio.window.open_tool("diff_compare")
    page.text_inputs.editors[0].setPlainText(BEFORE)
    page.text_inputs.editors[1].setPlainText(AFTER)
    page.compare_text()
    await studio.until(lambda: page.text_result, "a comparação não terminou")


SCENES: dict[str, Callable[[Studio], Awaitable[None]]] = {
    "inicio": home,
    "cofre": vault,
    "conversor-de-dados": convert,
    "leitor-de-jwt": jwt_token,
    "tarja": redaction,
    "ata": minutes,
    "renomear": rename,
    "comparador": compare,
}


# -- conferência e gravação ----------------------------------------------------
def private_terms(work: Path) -> list[str]:
    """O que não pode aparecer: o nome de usuário do Windows e as pastas deste computador.

    A pasta de trabalho entra para um caminho à vista ser recusado onde quer que ela fique.
    """
    home_dir = Path.home()
    user = os.environ.get("USERNAME") or home_dir.name
    return [user, str(home_dir), "\\Users\\", "AppData", str(work)]


def leaks(text: str, terms: list[str]) -> list[str]:
    """Termo curto vale como palavra inteira, para "ana" não acusar "semana"."""
    found = []
    for term in filter(None, terms):
        pattern = re.escape(term)
        if term.isalnum():
            pattern = rf"\b{pattern}\b"
        if re.search(pattern, text, re.IGNORECASE):
            found.append(term)
    return found


def shown_text(window) -> str:
    """Todo o texto da janela, inclusive o que está fora da parte visível.

    Dicas e colunas escondidas ficam de fora: a imagem não as mostra, e em renomear elas trazem a
    pasta dos arquivos.
    """
    from PySide6 import QtWidgets as widgets
    from PySide6.QtCore import Qt

    texts = []
    for item in window.findChildren(widgets.QWidget):
        for name in ("text", "toPlainText", "placeholderText", "currentText", "title"):
            if callable(read := getattr(item, name, None)):
                texts.append(str(read()))
        if isinstance(item, widgets.QHeaderView):
            continue  # usa o modelo da tabela, e leria de novo até as colunas escondidas
        if isinstance(item, widgets.QAbstractItemView) and (model := item.model()):
            hidden = getattr(item, "isColumnHidden", None)
            columns = 1 if isinstance(item, widgets.QListView) else model.columnCount()
            texts += [
                str(model.index(row, column).data(Qt.ItemDataRole.DisplayRole) or "")
                for row in range(model.rowCount())
                for column in range(columns)
                if not (hidden and hidden(column))
            ]
    return "\n".join(texts)


def write_png(pixels, file: Path) -> None:
    """Sem metadados, e com paleta para caber no limite."""
    from PIL import Image
    from PySide6.QtGui import QImage

    image = pixels.toImage().convertToFormat(QImage.Format.Format_RGB888)
    data = Image.frombytes(
        "RGB",
        (image.width(), image.height()),
        bytes(image.constBits()),
        "raw",
        "RGB",
        image.bytesPerLine(),
    )
    data.quantize(256, dither=Image.Dither.NONE).save(file, "PNG", optimize=True)
    if file.stat().st_size > MAX_BYTES:
        raise ValueError(f"{file.name} passou de {MAX_BYTES // 1024} KB")


async def _shoot(window, services, output: Path, mode: str, work: Path) -> None:
    from PySide6.QtWidgets import QApplication

    studio, terms = Studio(window, services, work), private_terms(work)
    window.show()
    for name, scene in SCENES.items():
        await scene(studio)
        await asyncio.sleep(0.5)
        if focused := QApplication.focusWidget():
            focused.clearFocus()  # o cursor pisca, e as imagens não sairiam iguais
        await asyncio.sleep(0.2)
        if found := leaks(shown_text(window), terms):
            raise ValueError(f"{name} mostra dado deste computador: {len(found)} termo(s)")
        write_png(window.grab(), output / f"{name}-{MODES[mode]}.png")


def shoot(output: Path, mode: str) -> None:
    """Roda no processo filho: um perfil novo e todas as telas num tema."""
    import qasync
    from PySide6.QtCore import Qt

    from featherbox.app import create_qt_app
    from featherbox.core.context import create_services
    from featherbox.core.env import EnvConfig
    from featherbox.core.events import set_dispatcher
    from featherbox.services.backup import AutoBackup, BackupManager
    from featherbox.ui import theme
    from featherbox.ui.main_window import MainWindow

    app = create_qt_app()
    folder = Path(os.environ["FEATHERBOX_DATA_DIR"])
    empty = {"deepseek_api_key": "", "google_client_id": "", "google_client_secret": ""}
    services = create_services(folder / mode, env=EnvConfig(_env_file=None, **empty))
    services.__dict__["deepseek"] = FakeAI()
    services.settings.update(theme_mode=mode)
    services.login.skip()
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    set_dispatcher(loop.call_soon_threadsafe)
    theme.apply_theme(app, "fluent", mode, services.paths.theme_cache)
    window = MainWindow(services, AutoBackup(BackupManager(services)))
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(*SIZE)
    # Fora do perfil e com nome curto: o renomear em lote recusa caminho acima de 259 caracteres, e
    # a pasta temporária do computador já pode ser funda.
    work = folder.parents[1] / mode[0]
    work.mkdir()
    try:
        with loop:
            loop.run_until_complete(_shoot(window, services, output, mode, work))
            window.allow_close = True
            window.shutdown()
            services.shutdown()
    finally:
        set_dispatcher(None)


def _child(output: Path, mode: str) -> int:
    sys.path.insert(0, str(ROOT))
    try:
        shoot(output, mode)
    except BaseException:
        (output / "erro.txt").write_text(traceback.format_exc(), "utf-8")
        return 1
    return 0


def generate(output: Path, modes: Iterable[str] = tuple(MODES)) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import executavel

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fb-", ignore_cleanup_errors=True) as folder:
        for mode in modes:
            made = Path(folder) / mode
            made.mkdir()
            env = executavel.isolated_environment(Path(folder) / f"perfil-{mode}")
            env |= {"QT_SCALE_FACTOR": "1", "QT_ENABLE_HIGHDPI_SCALING": "0", "PYTHONUTF8": "1"}
            command = [sys.executable, str(Path(__file__).resolve()), "--filho", mode]
            with executavel.opened([*command, "--saida", str(made)], env, ROOT) as running:
                watcher = executavel.Watcher(running)
                watcher.follow(180)
            if (error := made / "erro.txt").exists():
                raise RuntimeError(error.read_text("utf-8"))
            # No ambiente virtual, quem abre a janela é um filho do Python: isso não é problema.
            on_screen = any(window.on_user_desktop for window in watcher.windows.values())
            if on_screen or watcher.timed_out or watcher.leftovers:
                raise RuntimeError(
                    "As capturas não terminaram bem:\n" + "\n".join(watcher.problems())
                )
            for name in SCENES:
                file = f"{name}-{MODES[mode]}.png"
                (output / file).write_bytes((made / file).read_bytes())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera as imagens do README com dados inventados.")
    parser.add_argument("--saida", type=Path, default=ROOT / "docs" / "imagens")
    parser.add_argument("--filho", choices=MODES, help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    if options.filho:
        return _child(options.saida, options.filho)
    generate(options.saida)
    print(f"{len(SCENES) * len(MODES)} imagens em {options.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
