"""Tela: nada de rede sem clique, nada do texto fora da memória e nenhum número sem rótulo."""

import asyncio
import json
import socket
import threading
from datetime import date
from types import SimpleNamespace

import pytest
from loguru import logger
from PySide6.QtCore import QMimeData, QUrl

from featherbox.services.backup import BackupManager
from featherbox_kit.data import JsonData, MemoryData
from featherbox_kit.download import DownloadCancelled, ModelError
from featherbox_kit.qt.host import StandaloneContext

from .. import logic, prices, report, ui, ui_prices, vocab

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
        text = card.address.text()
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


@pytest.fixture
def fill(monkeypatch):
    """Responde à caixa de preço: preenche os campos e clica em salvar."""

    def prepare(model=None, band=None, save=True, **values):
        seen = []

        def answer(dialog):
            if model is not None:
                dialog.model.setText(model)
            if band is not None:
                dialog.band.setCurrentIndex(dialog.band.findText(band))
            for field, value in values.items():
                dialog.fields[field].setText(value)
            if save:
                dialog.save_button.click()
            seen.append(dialog.status.text())
            return dialog.result()

        monkeypatch.setattr(ui_prices.PriceDialog, "exec", answer)
        return seen

    return prepare


@pytest.fixture
def models_dev(monkeypatch):
    calls = []
    fetch_updates = prices.fetch_updates
    cost = {"input": 3, "output": 12}
    item = {"name": "N", "modalities": {"input": ["text"], "output": ["text"]}, "cost": cost}
    models = {"gpt-4o": item} | {f"gpt-novo-{i}": item for i in range(65)}

    async def fetch(url, **options):
        calls.append(url)
        await asyncio.sleep(0)
        return SimpleNamespace(data=json.dumps({"openai": {"models": models}}).encode())

    monkeypatch.setattr(prices, "fetch_updates", lambda table: fetch_updates(table, fetch=fetch))
    return calls


def test_editar_reabrir_e_restaurar(make_page, count, fill, monkeypatch, tmp_path):
    data = JsonData(tmp_path / "dados.json")
    page = make_page(data)
    changes = []
    monkeypatch.setattr(page.ctx, "confirm_change", lambda: changes.append(1))
    count(page, "a" * 4000)
    select(page, OPUS)
    fill(input="7,5", cache_read="")
    page.edit_button.click()
    today = f"{date.today():%d/%m/%Y}"
    assert changes == [1] and page.selected_model() == OPUS
    assert cells(page, OPUS)[3:] == [
        "cerca de US$ 0,0075",
        "não se aplica",
        "informado por você",
        today,
    ]

    again = make_page(data)
    assert cells(again, OPUS)[5:] == ["informado por você", today]
    again.cached.setValue(10)
    count(again, "a" * 4000)
    assert "cache lido" in select(again, OPUS) and "é desconhecido" in again.details.text()
    asked = []
    monkeypatch.setattr(
        ui.dialogs, "confirm", lambda *args: asked.append(args[2]) or len(asked) > 1
    )
    again.restore_button.click()
    assert cells(again, OPUS)[5] == "informado por você"
    again.restore_button.click()
    assert cells(again, OPUS)[5] == "página oficial" and not again.restore_button.isEnabled()
    assert data.get("precos")["precos"] == []


@pytest.mark.parametrize("value", ["", "-1", "abc", "1.234,5", "99999", "1e5", "NaN"])
def test_preco_invalido_nao_e_aceito(make_page, fill, value):
    page = make_page()
    select(page, OPUS)
    seen = fill(input=value)
    page.edit_button.click()
    assert seen[0] and cells(page, OPUS)[5] == "página oficial"
    assert page.ctx.data.get("precos") is None


def test_cancelar_a_edicao_nao_grava(make_page, fill):
    page = make_page()
    select(page, OPUS)
    fill(input="7", save=False)
    page.edit_button.click()
    assert page.ctx.data.get("precos") is None


def test_acrescentar_e_retirar_modelo(make_page, count, fill, monkeypatch):
    page = make_page()
    page.search.setText("outro/x")
    count(page, "a" * 4000)
    select(page, "outro/x")
    assert page.edit_button.text() == "Informar preço…" and not page.restore_button.isEnabled()
    fill(input="1", output="2")
    page.edit_button.click()
    assert cells(page, "outro/x")[1:4] == ["cerca de 1.000", "Estimativa", "cerca de US$ 0,001"]
    seen = fill(model="gpt-4o", input="1", output="2")
    page.search.clear()
    page.prices_card.add_button.click()
    assert "já está na tabela" in seen[0]
    select(page, "outro/x")
    assert page.restore_button.text() == "Retirar da tabela"
    monkeypatch.setattr(ui.dialogs, "confirm", lambda *args: True)
    page.restore_button.click()
    assert page.grid.rowCount() == 14


def test_faixa_escolhida_e_a_unica_que_muda(make_page, fill):
    page = make_page()
    select(page, "deepseek/deepseek-flash")
    fill(band="pico", input="9")
    page.edit_button.click()
    assert cells(page, "deepseek/deepseek-flash")[5] == "página oficial / informado por você"


def test_falha_ao_gravar_mantem_a_tabela(make_page, fill, tmp_path):
    (tmp_path / "dados.json").write_text("{", encoding="utf-8")
    page = make_page(JsonData(tmp_path / "dados.json"))
    assert "ilegível" in page.price_problem.text() and page.grid.rowCount() == 14
    select(page, OPUS)
    fill(input="7")
    page.edit_button.click()
    assert cells(page, OPUS)[5] == "página oficial" and "ilegível" in page.price_problem.text()


def test_preco_salvo_invalido_e_avisado(make_page):
    data = MemoryData()
    data.set("precos", {"versao": 1, "precos": [{"modelo": OPUS, "origem": "editado"}]})
    page = make_page(data)
    assert f"{OPUS} é inválido" in page.price_problem.text()
    assert cells(page, OPUS)[5] == "página oficial"


def test_atualizacao_avisa_antes_e_so_muda_ao_aplicar(make_page, wait, count, models_dev):
    page = make_page()
    card = page.prices_card
    assert models_dev == [] and "não é a página oficial" in card.warning.text()
    assert "7 MB" in card.warning.text() and prices.UPDATE_URL in card.warning.text()
    select(page, OPUS)
    card.update_button.click()
    assert not page.edit_button.isEnabled()
    wait(card.task)
    assert models_dev == [prices.UPDATE_URL] and page.grid.rowCount() == 14
    assert card.preview.toPlainText().count("\n") == 65 and not card.preview.isHidden()
    assert "66 mudanças" in card.status.text() and "não oficial" in card.status.text()
    card.discard_button.click()
    assert page.ctx.data.get("precos") is None and card.preview.isHidden()
    assert page.grid.rowCount() == 14 and page.edit_button.isEnabled()

    card.update_button.click()
    wait(card.task)
    card.apply_button.click()
    today = f"{date.today():%d/%m/%Y}"
    assert page.grid.rowCount() == 79
    assert cells(page, "openai/gpt-4o")[5:] == ["models.dev, não oficial", today]
    assert "models.dev, não oficial" in select(page, "openai/gpt-novo-64")
    assert "não são da página oficial" in page.price_note.text()
    assert cells(page, OPUS)[5] == "página oficial"
    count(page, "abcd")
    assert cells(page, "openai/gpt-novo-64")[1] == "cerca de 1"
    card.update_button.click()
    wait(card.task)
    assert "Nenhum preço mudou" in card.status.text() and card.proposal is None


def test_atualizacao_cancelada_ou_com_falha(make_page, wait, models_dev, monkeypatch):
    page = make_page()
    card = page.prices_card
    card.update_button.click()
    task = card.task
    card.update_button.click()
    wait(task)
    assert task.cancelled() and card.proposal is None and "cancelada" in card.status.text()
    for error, expected in (
        (logic.TokenError("Sem rede."), "Sem rede."),
        (KeyError("x"), "KeyError"),
    ):

        async def broken(table, error=error):
            raise error

        monkeypatch.setattr(prices, "fetch_updates", broken)
        card.update_button.click()
        wait(card.task)
        assert expected in card.status.text() and page.grid.rowCount() == 14


def test_backup_restaurado_troca_os_precos_e_abandona_a_proposta(make_page, wait, fill, models_dev):
    page = make_page()
    select(page, OPUS)
    fill(input="7,5")
    page.edit_button.click()
    saved = page.ctx.data.get("precos")
    page.ctx.data.delete("precos")
    page.ctx.data_restored.emit()
    assert cells(page, OPUS)[5] == "página oficial"
    page.prices_card.update_button.click()
    wait(page.prices_card.task)
    page.ctx.data.set("precos", saved)
    page.ctx.data_restored.emit()
    assert cells(page, OPUS)[5] == "informado por você" and page.prices_card.proposal is None


def test_pico_informado_deixa_de_ser_desconhecido(make_page, fill):
    data = MemoryData()
    old = prices.PriceTable.load().prices("deepseek-flash")[0]
    row = {
        "modelo": "deepseek/deepseek-v9",
        "faixa": "fora_do_pico",
        "acima_de": 0,
        "origem": "atualizado",
        "nome": "V9",
        "entrada": "1",
        "saida": "2",
        "cache_lido": None,
        "cache_gravado": None,
        "fonte": "models.dev",
        "conferido_em": old.checked.isoformat(),
        "nota": f"{prices.UPDATE_NOTE} {prices.PEAK_NOTE}",
    }
    data.set("precos", {"versao": 1, "precos": [row]})
    page = make_page(data)
    assert cells(page, row["modelo"])[4] == "preço desconhecido"
    assert "Custo no pico: preço desconhecido" in select(page, row["modelo"])
    fill(band="pico", input="3", output="4")
    page.edit_button.click()
    assert cells(page, row["modelo"])[4:6] == ["—", "models.dev, não oficial / informado por você"]
    assert "desconhecido." not in page.details.text()


def test_no_app_o_texto_nao_vai_para_os_dados_nem_para_o_log(
    qtbot, make_services, count, fill, tmp_path, caplog
):
    services = make_services()
    ctx = services.tool_context("tokens_custo")
    page = ctx.app.registry.page_class("tokens_custo")(ctx)
    qtbot.addWidget(page)
    lines = []
    sink = logger.add(lines.append, level=0, backtrace=True, diagnose=True)
    caplog.set_level(0)
    try:
        count(page, f"{MARK} " * 50)
        assert cells(page, OPUS)[2] == "Estimativa"
        select(page, OPUS)
        fill(input="7,5")
        page.edit_button.click()
        assert cells(page, OPUS)[5] == "informado por você"
    finally:
        logger.remove(sink)
        page.shutdown()
    assert MARK not in "".join(map(str, lines)) + caplog.text
    assert MARK not in str(ctx.data.get("precos")) and ctx.files.pending() == []
    # O banco é cifrado: em vez de procurar o texto nele, confere que só os preços foram guardados.
    rows = services.db.execute("SELECT item_id FROM tool_data WHERE tool_id = 'tokens_custo'")
    assert [tuple(row) for row in rows] == [("precos",)]
    others = [f for f in tmp_path.rglob("*") if f.is_file() and ".duckdb" not in f.name]
    assert not any(MARK.encode() in file.read_bytes() for file in others)


def test_backup_do_app_devolve_os_precos(qtbot, make_services, fill):
    services = make_services()
    ctx = services.tool_context("tokens_custo")
    page = ctx.app.registry.page_class("tokens_custo")(ctx)
    qtbot.addWidget(page)
    select(page, OPUS)
    fill(input="7,5")
    page.edit_button.click()
    manager = BackupManager(services)
    manager.set_password("recuperacao ficticia", n=2**12)
    backup = manager.export()
    select(page, OPUS)
    fill(input="8")
    page.edit_button.click()
    manager.restore(backup, "recuperacao ficticia")
    assert "US$ 7,5;" in select(page, OPUS) and cells(page, OPUS)[5] == "informado por você"
    page.shutdown()
