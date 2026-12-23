"""Dados gravados pela versão 0.1 continuam abrindo nas telas que os usam.

``dados/backup-v01.zip`` foi gerado uma única vez, com o código do commit 3e9a748 (a gravação de
dados é a mesma da v0.1): um perfil vazio recebeu ``SETTINGS`` e ``RECORDS`` por
``ToolData.add``/``set``, e ``BackupManager.export`` gravou o arquivo com ``PASSWORD`` e
``n=2**14``. Tudo é fictício. Nunca gere o arquivo de novo: ele é a prova de que dado antigo abre.
Se um teste daqui falhar, corrija o código, não o arquivo.

As telas são conferidas pelo que mostram, não por atributos internos, para o teste valer sem
mudança depois da conversão de cada ferramenta.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QTableWidget,
)

from featherbox.services.backup import BackupManager

BACKUP = Path(__file__).parent / "dados" / "backup-v01.zip"
SHA256 = "fd374dc08e68b005d49da00242d6ff7d61cf61a422a3623a97aaf033dc6bb3a0"
PASSWORD = "senha fictícia de teste"
SETTINGS = {"ping_interval_minutes": 37}
FOLDER = "C:\\Users\\Public"
STYLE = "Oi, João! Já está tudo certo por aí?\nQualquer coisa me avisa, tá bom?"
RECORDS = {
    ("ping", "alvos"): [
        {"url": "https://api.exemplo.test/saude"},
        {"url": "http://loja.exemplo.test:8080/situação"},
    ],
    ("painel_status", "projetos"): [
        {
            "name": "Padaria São José",
            "endpoints": [
                {"url": "https://padaria.test/saude", "label": "Produção"},
                {"url": "https://homologacao.padaria.test", "label": ""},
            ],
        },
        {"name": "Agenda", "endpoints": [{"url": "https://agenda.test", "label": "Site"}]},
    ],
    ("snippets", "snippets"): [
        {
            "title": "Listar serviços",
            "content": "Get-Service |\n  Select-Object -First 5",
            "kind": "powershell",
            "tags": ["windows", "serviços"],
            "description": "Os cinco primeiros serviços",
        },
        {
            "title": "Mostrar versão",
            "content": "ver",
            "kind": "cmd",
            "tags": [],
            "description": "",
        },
        {
            "title": "Saudação",
            "content": "Olá! Obrigado pelo contato.\nAté amanhã, às 9h.",
            "kind": "texto",
            "tags": ["e-mail"],
            "description": "Resposta padrão",
        },
    ],
}
VALUES = {("tone_checker", "estilo"): STYLE, ("youtube", "pasta"): FOLDER}
STRANGE = [None, 7, "texto", [], {}, {"url": 5}, {"name": 1}, {"title": "só o título"}]


@pytest.fixture
def restored(make_services):
    services = make_services()
    count = BackupManager(services).restore(BACKUP.read_bytes(), PASSWORD)
    assert count == sum(map(len, RECORDS.values())) + len(VALUES)
    return services


@pytest.fixture
def open_page(qtbot, restored):
    pages = []

    def factory(tool_id: str):
        page = restored.registry.page_class(tool_id)(restored.tool_context(tool_id))
        qtbot.addWidget(page)
        pages.append(page)
        return page

    yield factory
    for page in pages:
        page.shutdown()


def _shown(page) -> str:
    """Todo o texto que a tela mostra, inclusive em campos, listas e tabelas."""
    texts = [w.text() for kind in (QLabel, QLineEdit) for w in page.findChildren(kind)]
    texts += [w.toPlainText() for w in page.findChildren(QPlainTextEdit)]
    texts += [w.currentText() for w in page.findChildren(QComboBox)]
    for items in page.findChildren(QListWidget):
        texts += [items.item(i).text() for i in range(items.count())]
    for table in page.findChildren(QTableWidget):
        cells = [
            table.item(r, c) for r in range(table.rowCount()) for c in range(table.columnCount())
        ]
        texts += [cell.text() for cell in cells if cell is not None]
    return "\n".join(texts)


def _button(page, text: str) -> QAbstractButton:
    return next(b for b in page.findChildren(QAbstractButton) if b.text() == text)


def test_backup_file_was_never_rewritten():
    assert hashlib.sha256(BACKUP.read_bytes()).hexdigest() == SHA256


def test_opening_the_pages_keeps_every_record(restored, open_page):
    for tool_id in sorted({tool for tool, _ in (*RECORDS, *VALUES)}):
        open_page(tool_id)
    for (tool_id, collection), expected in RECORDS.items():
        stored = restored.tool_context(tool_id).data.items(collection)
        assert [value for _, value in stored] == expected
    for (tool_id, key), expected in VALUES.items():
        assert restored.tool_context(tool_id).data.get(key) == expected


def test_ping_shows_addresses_and_saved_interval(open_page):
    text = _shown(open_page("ping"))
    for record in RECORDS["ping", "alvos"]:
        assert record["url"] in text
    assert "37 min" in text


def test_painel_status_shows_projects(open_page):
    text = _shown(open_page("painel_status"))
    for project in RECORDS["painel_status", "projetos"]:
        assert project["name"] in text
        for endpoint in project["endpoints"]:
            assert endpoint["url"] in text and endpoint["label"] in text


def test_snippets_show_every_field(open_page):
    page = open_page("snippets")
    (items,) = page.findChildren(QListWidget)
    assert items.count() == 3
    for record in RECORDS["snippets", "snippets"]:
        row = next(i for i in range(3) if items.item(i).text().startswith(record["title"]))
        items.setCurrentRow(row)
        text = _shown(page)
        for expected in (record["content"], record["description"], ", ".join(record["tags"])):
            assert expected in text
        runnable = record["kind"] != "texto"
        assert _button(page, "Revisar e rodar").isEnabled() == runnable


def test_tone_checker_shows_saved_style(open_page):
    assert STYLE in _shown(open_page("tone_checker"))


@pytest.mark.skipif(not Path(FOLDER).is_dir(), reason="a pasta pública só existe no Windows")
def test_youtube_uses_saved_folder(open_page):
    assert FOLDER in _shown(open_page("youtube"))


@pytest.mark.parametrize(("tool_id", "collection"), RECORDS)
def test_strange_records_are_ignored(restored, open_page, tool_id, collection):
    data = restored.tool_context(tool_id).data
    for value in STRANGE:
        data.add(collection, value)
    page = open_page(tool_id)
    text = _shown(page)
    for record in RECORDS[tool_id, collection]:
        assert next(iter(record.values())) in text
    assert "só o título" not in text
    for items in page.findChildren(QListWidget):
        assert items.count() == len(RECORDS[tool_id, collection])


@pytest.mark.parametrize("kind", ["bash", "PowerShell", None, ["cmd"], {"cmd": 1}])
def test_strange_snippet_kind_is_only_text(restored, open_page, kind):
    record = {"title": "Adulterado", "content": "calc", "kind": kind, "tags": 3, "description": 4}
    restored.tool_context("snippets").data.add("snippets", record)
    page = open_page("snippets")
    (items,) = page.findChildren(QListWidget)
    row = next(i for i in range(items.count()) if items.item(i).text().startswith("Adulterado"))
    items.setCurrentRow(row)
    assert "calc" in _shown(page)
    assert not _button(page, "Revisar e rodar").isEnabled()


def test_strange_style_is_ignored(restored, open_page):
    restored.tool_context("tone_checker").data.set("estilo", ["não", "é", "texto"])
    assert STYLE not in _shown(open_page("tone_checker"))


def test_missing_youtube_folder_falls_back(restored, open_page):
    restored.tool_context("youtube").data.set("pasta", "C:\\pasta-que-nao-existe-aqui")
    assert "pasta-que-nao-existe-aqui" not in _shown(open_page("youtube"))
