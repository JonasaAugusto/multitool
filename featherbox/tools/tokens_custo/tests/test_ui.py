"""Tela: nada de rede sem clique, nada do texto fora da memória e nenhum número sem rótulo."""

import asyncio
import socket
import threading
from datetime import date

import pytest
from PySide6.QtCore import QMimeData, QUrl

from featherbox_kit.download import DownloadCancelled, ModelError
from featherbox_kit.qt.host import StandaloneContext

from .. import logic, report, ui, vocab

MARK = "marcador-secreto-7391"
OPUS = "anthropic/claude-opus-5-6"


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.run_until_complete(asyncio.sleep(0))
    loop.run_until_complete(loop.shutdown_default_executor())
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture(autouse=True)
def no_network(monkeypatch, loop):  # depois do laço, que cria os sockets dele
    def refuse(*args, **kwargs):
        raise AssertionError("tentou usar a rede")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def wait(loop):
    def run(task):
        loop.run_until_complete(asyncio.wait([task]))
        loop.run_until_complete(asyncio.sleep(0))

    return run


@pytest.fixture
def make_page(qtbot, loop, tmp_path):
    pages = []

    def build(data=None):
        context = StandaloneContext("tokens_custo", models_dir=tmp_path / "modelos", data=data)
        page = ui.TokensPage(context)
        qtbot.addWidget(page)
        pages.append(page)
        page.resize(900, 1200)
        return page

    yield build
    for page in pages:
        page.shutdown()
        loop.run_until_complete(page.ctx.cancel_tasks())
        page.ctx.close()


@pytest.fixture
def count(wait):
    def run(page, text=None):
        if text is not None:
            page.text.setPlainText(text)
        page.count_now()
        while page.task is not None:
            wait(page.task)

    return run


def cells(page, model) -> list[str]:
    index = next(i for i, line in enumerate(page.lines) if line.model == model)
    return [page.grid.item(index, column).text() for column in range(page.grid.columnCount())]


def select(page, model) -> str:
    page.grid.selectRow(next(i for i, line in enumerate(page.lines) if line.model == model))
    return page.details.text()


def test_abrir_mostra_precos_datados_e_nao_conta(make_page):
    page = make_page()
    assert page.task is None and page.grid.rowCount() == 14
    assert cells(page, OPUS)[1:] == ["—", "—", "—", "não se aplica", "página oficial", "24/12/2026"]
    assert "dólar" in page.price_note.text() and "24/12/2026" in page.price_note.text()
    text = select(page, OPUS)
    assert "entrada US$ 4;" in text and "https://platform.claude.com/" in text


def test_contagem_e_custo_de_um_texto(make_page, count):
    page = make_page()
    page.output.setValue(1000)
    count(page, "Olá, mundo")
    assert cells(page, OPUS)[1:5] == [
        "cerca de 3",
        "Estimativa",
        "cerca de US$ 0,02",
        "não se aplica",
    ]
    assert cells(page, "deepseek/deepseek-flash")[3:5] == [
        "cerca de US$ 0,0006",
        "cerca de US$ 0,0012",
    ]
    text = select(page, OPUS)
    assert "Estimativa grosseira" in text and "saída: US$ 0,02 (preço: US$ 20 por 1 milhão)" in text
    assert "entrada sem cache: cerca de US$ 0,000012" in text
    page.cached.setValue(999)
    assert cells(page, OPUS)[3] == "não calculado" and "não podem passar" in page.details.text()
    assert page.selected_model() == OPUS
    count(page, "")
    assert cells(page, OPUS)[1] == "—" and page.status.isHidden()


def test_contagem_exata_e_dita_exata(make_page, count, monkeypatch):
    exact = logic.Count(1234, True, "vocabulário", "")
    monkeypatch.setattr(
        logic, "count_many", lambda text, models, folder: dict.fromkeys(models, exact)
    )
    page = make_page()
    count(page, "x")
    assert cells(page, "openai/gpt-4o")[1:4] == ["1.234", "Exata", "US$ 0,00308"]
    assert report.EXACT in select(page, "openai/gpt-4o")


def test_modelo_sem_preco_nao_mostra_zero(make_page, count):
    page = make_page()
    page.apply_params({"modelo": "outro/x", "nada": 1})
    count(page, "Olá, mundo")
    assert cells(page, "outro/x")[1:] == [
        "cerca de 3",
        "Estimativa",
        *["preço desconhecido"] * 3,
        "—",
    ]
    assert report.NO_PRICE in select(page, "outro/x") and "US$ 0" not in page.details.text()
    page.search.clear()
    assert page.grid.rowCount() == 14


def test_busca(make_page):
    page = make_page()

    def visible():
        return [n.model for i, n in enumerate(page.lines) if not page.grid.isRowHidden(i)]

    page.search.setText("GOOGLE")
    assert len(visible()) == 3
    page.search.setText("opus")
    assert visible() == [OPUS]
    page.search.setText("zzz")
    assert visible() == [] and "Nenhum modelo" in page.price_note.text()
    page.search.clear()
    assert len(visible()) == 14 and "dólar" in page.price_note.text()


def test_preco_velho_pede_conferencia(make_page, monkeypatch):
    class Later(date):
        @classmethod
        def today(cls):
            return cls(2027, 3, 1)

    monkeypatch.setattr(ui, "date", Later)
    page = make_page()
    assert cells(page, OPUS)[6] == "24/12/2026, confira na fonte"
    assert "mais de 60 dias" in page.price_note.text()


def test_mudanca_durante_a_contagem_descarta_o_resultado_velho(make_page, wait, monkeypatch):
    page = make_page()
    release, calls = threading.Event(), []
    count_many = logic.count_many

    def slow(text, *args):
        calls.append(text)
        release.wait(10)
        return count_many(text, *args)

    monkeypatch.setattr(logic, "count_many", slow)
    page.text.setPlainText("a" * 400)
    page.count_now()
    first = page.task
    page.text.setPlainText("a" * 4)
    page.count_now()
    page.count_now()
    assert page.task is first
    release.set()
    wait(first)
    assert page.counts == {} and page.task is not first
    wait(page.task)
    assert cells(page, OPUS)[1] == "cerca de 1" and calls == ["a" * 400, "a" * 4]


def test_digitar_agenda_uma_contagem(make_page, monkeypatch):
    page = make_page()
    page.text.setPlainText("abc")
    assert page._timer.isActive() and page._timer.interval() == 500 and page.task is None


def test_texto_grande_colado_fica_fora_da_caixa(make_page, count):
    page = make_page()
    page.text.setPlainText("início fim")
    cursor = page.text.textCursor()
    cursor.setPosition(7)
    page.text.setTextCursor(cursor)
    data = QMimeData()
    data.setText("x" * ui.LARGE_TEXT + "\r\n")
    page.text.insertFromMimeData(data)
    assert page.loaded == "início " + "x" * ui.LARGE_TEXT + "\nfim"
    assert page.text.isHidden() and page.text.toPlainText() == ""
    assert "100.011 caracteres" in page.loaded_note.text()
    count(page)
    assert cells(page, OPUS)[1] == "cerca de 25.003"
    page.clear_button.click()
    assert page.loaded is None and not page.text.isHidden() and page.counts == {}


def test_arquivo(make_page, wait, count, tmp_path):
    file = tmp_path / "texto.md"
    file.write_bytes("\ufeffOlá,\r\nmundo".encode())
    page = make_page()
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(file))])
    page.text.insertFromMimeData(data)
    wait(page.read_task)
    assert page.loaded == "Olá,\nmundo" and "Arquivo texto.md: 10" in page.loaded_note.text()
    page.clear_loaded()
    for content, expected in ((b"\xe9 ", "UTF-8"), (b"a\0b", "não parece ser de texto")):
        file.write_bytes(content)
        wait(page.open_file(file))
        assert expected in page.status.text() and page.loaded is None
    wait(page.open_file(tmp_path / "falta.txt"))
    assert page.status.text() == "Não foi possível ler o arquivo."


def test_arquivo_grande_demais_e_recusado(make_page, wait, tmp_path, monkeypatch):
    monkeypatch.setattr(logic, "MAX_CHARS", 3)
    page = make_page()
    for content in (b"a" * 4, b"a" * 13):
        (tmp_path / "x.txt").write_bytes(content)
        wait(page.open_file(tmp_path / "x.txt"))
        assert "limite de 3" in page.status.text() and page.loaded is None


def test_erro_inesperado_nao_leva_o_texto_ao_log(make_page, count, monkeypatch, caplog):
    def broken(text, *args):
        raise RuntimeError(text)

    monkeypatch.setattr(logic, "count_many", broken)
    page = make_page()
    count(page, MARK)
    assert page.status.text() == "Falha inesperada (RuntimeError)."
    assert "RuntimeError" in caplog.text and MARK not in caplog.text


def test_encerrar_durante_a_contagem(make_page, wait):
    page = make_page()
    page.text.setPlainText("abc")
    page.count_now()
    task = page.task
    page.shutdown()
    wait(task)
    assert task.cancelled() and page.counts == {}
    page.ctx.data_restored.emit()  # sem assinatura, nada acontece


def test_vocabulario_mostra_origem_e_tamanho_antes_do_clique(make_page):
    page = make_page()
    for name, size in (("deepseek", "6 MB"), ("o200k", "9 MB")):
        card = page.vocabularies[name]
        text = card.address.text().replace("\u200b", "")
        assert size in text and "MIT" in text and vocab.VOCABULARIES[name].source in text
        assert card.task is None and card.run_button.text() == "Baixar"


def test_vocabulario_baixado_refaz_a_contagem(make_page, wait, monkeypatch):
    calls = []
    monkeypatch.setattr(vocab, "download", lambda *args: calls.append(args[1]))
    page = make_page()
    page.text.setPlainText("abc")
    page.vocabularies["o200k"].run_button.click()
    card = page.vocabularies["o200k"]
    assert card.run_button.text() == "Cancelar"
    wait(card.task)
    assert calls == ["o200k"] and card.task is None and page.task is not None


def test_download_cancelado_e_com_falha(make_page, wait, monkeypatch):
    def endless(folder, name, progress, cancel):
        progress.stage = "Baixando x"
        assert cancel.wait(10)
        raise DownloadCancelled("Cancelado.")

    monkeypatch.setattr(vocab, "download", endless)
    card = make_page().vocabularies["deepseek"]
    card.run_button.click()
    task = card.task
    card.run_button.click()
    assert card.run_button.text() == "Cancelando…" and not card.run_button.isEnabled()
    wait(task)
    assert "Interrompido" in card.status.text() and card.run_button.text() == "Baixar"
    for error, expected in (
        (ModelError("Sem conexão."), "Sem conexão."),
        (KeyError("x"), "KeyError"),
    ):

        def broken(*args, error=error):
            raise error

        monkeypatch.setattr(vocab, "download", broken)
        card.run_button.click()
        wait(card.task)
        assert expected in card.status.text() and card.run_button.isEnabled()
