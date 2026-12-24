import asyncio
import json
import threading

import pytest

from featherbox.ui import dialogs

from .. import logic
from ..schema import parse_schema
from .test_logic import EMAIL, FIELDS, REPLY, answer


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def make_page(qtbot, make_services, fake_deepseek):
    def factory(key: str = "chave-de-teste"):
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key=key)
        ctx = services.tool_context("fake_data")
        page = services.registry.page_class("fake_data")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


def finish(loop, page):
    """Espera o que roda neste computador, sem IA."""
    loop.run_until_complete(asyncio.wait([page.task]))


def send(loop, page, prompt=None):
    """Revisa e envia, como a pessoa faria."""
    if prompt is not None:
        page.prompt.setPlainText(prompt)
    page.review()
    loop.run_until_complete(asyncio.wait([page.ai.send_now()]))


def sent_text(request):
    return "\n\n".join(m["content"] for m in request["messages"] if m["role"] != "system")


def column(page, name):
    names = [page.table.horizontalHeaderItem(i).text() for i in range(page.table.columnCount())]
    index = names.index(name)
    return [page.table.item(row, index).text() for row in range(page.table.rowCount())]


def test_page_chat_export_and_save(loop, make_page, fake_deepseek, tmp_path, monkeypatch):
    page = make_page()
    page.apply_params({"cenario": "2 leads", "formato": "csv"})
    fake_deepseek.reply = REPLY
    page.review()
    assert fake_deepseek.requests == []  # a prévia não envia
    task = page.ai.send_now()
    assert not page.ai.run_button.isEnabled()
    loop.run_until_complete(asyncio.wait([task]))
    names = [record["nome"] for record in page.conversation.records]
    assert len(names) == 2 and column(page, "nome") == names
    assert "2 registros" in page.summary.text() and "Dois leads." in page.transcript.toPlainText()
    assert page.ai.run_button.isEnabled() and not page.prompt.toPlainText()
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash"
    assert request["response_format"] == {"type": "json_object"}

    assert page.ctx.app.trash.count_pending() == 0
    page.export_file()
    finish(loop, page)
    assert page.ctx.app.trash.count_pending() == 1
    target = tmp_path / "saida" / "dados.csv"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    assert page.save_button.save() == target
    assert names[1] in target.read_text("utf-8-sig")

    page.reset()
    assert not page.transcript.toPlainText() and not page.export_button.isEnabled()
    assert page.table.rowCount() == 0


def test_what_goes_is_exactly_the_preview(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = answer(quantidade=3)
    for prompt in (f"clientes como {EMAIL}", "adicione a cidade"):
        page.prompt.setPlainText(prompt)
        page.review()
        shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
        loop.run_until_complete(asyncio.wait([page.ai.send_now()]))
        request = fake_deepseek.requests[-1]
        assert sent_text(request) == shown and EMAIL not in shown and "[[EMAIL-" in shown
        assert request["messages"][0] == {"role": "system", "content": instructions}
    assert len(fake_deepseek.requests) == 2


def test_the_mask_box_releases_personal_data(loop, make_page, fake_deepseek):
    page = make_page()
    page.ai.mask_box.setChecked(False)
    page.prompt.setPlainText(f"clientes como {EMAIL}")
    page.review()
    assert EMAIL in page.ai.preview.toPlainText()


@pytest.mark.parametrize("name", ["prompt", "count", "seed"])
def test_changing_an_input_closes_the_preview(make_page, fake_deepseek, name):
    page = make_page()
    page.prompt.setPlainText("clientes")
    page.review()
    assert not page.ai.preview_box.isHidden()
    field = getattr(page, name)
    field.setPlainText("outro") if name == "prompt" else field.setText("5")
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    assert fake_deepseek.requests == []


def test_typed_quantity_and_seed_with_one_request_only(loop, make_page, fake_deepseek):
    page = make_page()
    page.count.setText("1.000")
    page.seed.setText("7")
    fake_deepseek.reply = answer(quantidade=10)
    send(loop, page, "10 clientes")
    schema = parse_schema({"campos": FIELDS, "quantidade": 1000})
    expected = logic.regenerate(schema, seed=7).records
    assert page.conversation.records == expected
    assert page.table.rowCount() == 50
    assert column(page, "email") == [record["email"] for record in expected[:50]]
    assert "1.000 registros, semente 7" in page.summary.text()
    page.export_file()
    finish(loop, page)
    assert json.loads(page.save_button.artifact.path.read_bytes()) == expected

    page.seed.setText("8")
    page.generate_again()
    finish(loop, page)
    other = page.conversation.records
    assert len(other) == 1000 and other != expected and page.save_button.artifact is None
    page.seed.clear()
    page.generate_again()
    finish(loop, page)
    assert page.conversation.records not in (expected, other)
    page.keep_seed_button.click()
    assert page.seed.text() == str(page.conversation.seed)
    page.seed.setText("7")
    page.count.setText("1200")
    page.generate_again()
    finish(loop, page)
    assert page.conversation.records[:1000] == expected
    assert len(fake_deepseek.requests) == 1  # gerar, repetir e trocar a semente: um pedido só


def test_no_generated_record_goes_to_the_ai(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = answer(quantidade=400)
    send(loop, page, "400 clientes")
    page.generate_again()
    finish(loop, page)
    before = page.conversation.records
    fake_deepseek.reply = answer(FIELDS[:3], quantidade=300)
    send(loop, page, "300 e sem valor")
    sent = str(fake_deepseek.requests[1]["messages"])
    for record in before:
        assert record["email"] not in sent and record["nome"] not in sent
    assert [r["email"] for r in page.conversation.records] == [r["email"] for r in before[:300]]


def test_warnings_stay_visible_in_words_and_color(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = answer(quantidade=5)
    send(loop, page, "5 clientes")
    assert page.warnings.isHidden()
    fake_deepseek.reply = answer(FIELDS[:3], quantidade=4, nao_atendido=["Somar os valores"])
    send(loop, page, "4, sem valor, com a soma")
    text = page.warnings.text()
    assert text.startswith("Atenção:") and page.warnings.property("level") == "warn"
    assert "Não atendido: Somar os valores" in text and "1 registro do conjunto anterior" in text
    assert "Colunas que saíram: valor." in text and not page.warnings.isHidden()


def test_invalid_documents_are_explained(make_page):
    page = make_page()
    texts = [label.text() for label in page.findChildren(type(page.summary))]
    assert any("CPF, CNPJ e telefone são inválidos de propósito" in text for text in texts)


def test_long_generation_does_not_block_and_reset_discards_it(
    loop, make_page, fake_deepseek, monkeypatch
):
    page = make_page()
    fake_deepseek.reply = answer(quantidade=2)
    send(loop, page, "2 clientes")
    main, release, used = threading.get_ident(), threading.Event(), []
    original = logic.regenerate

    def slow(*args):
        used.append(threading.get_ident())
        release.wait(10)
        return original(*args)

    monkeypatch.setattr(logic, "regenerate", slow)
    page.count.setText("10000")
    page.generate_again()
    task = page.task

    async def ticks():
        for _ in range(5):
            await asyncio.sleep(0.01)

    loop.run_until_complete(ticks())  # a interface continua atendendo
    assert used and used[0] != main and not task.done()
    assert not page.again_button.isEnabled() and not page.ai.run_button.isEnabled()
    page.review()
    assert page.ai.preview_box.isHidden()
    page.reset()
    release.set()
    loop.run_until_complete(asyncio.wait([task]))
    loop.run_until_complete(ticks())
    assert not page.conversation.records and page.table.rowCount() == 0
    assert page.ai.run_button.isEnabled() and page.summary.text() == "Nada gerado ainda."


def test_ten_thousand_records(loop, make_page, fake_deepseek):
    page = make_page()
    page.count.setText("10000")
    fake_deepseek.reply = answer()
    send(loop, page, "clientes")
    assert len(page.conversation.records) == 10_000 and page.table.rowCount() == 50


def test_regeneration_error_keeps_the_current_set(loop, make_page, fake_deepseek):
    page = make_page()
    field = {"nome": "n", "tipo": "inteiro", "minimo": 1, "maximo": 5, "unico": True}
    fake_deepseek.reply = answer([field], quantidade=5)
    send(loop, page, "5 números")
    before = page.conversation.records
    page.count.setText("6")
    page.generate_again()
    finish(loop, page)
    assert "valores diferentes" in page.status.text() and page.conversation.records is before
    assert page.again_button.isEnabled()


@pytest.mark.parametrize(
    "count,seed,expected",
    [("mil", "", "número inteiro"), ("10001", "", "10.000"), ("0", "", "1"), ("", "x", "semente")],
)
def test_bad_numbers_send_nothing(make_page, fake_deepseek, count, seed, expected):
    page = make_page()
    page.prompt.setPlainText("clientes")
    page.count.setText(count)
    page.seed.setText(seed)
    page.review()
    assert expected in page.ai.status.text() and page.ai.preview_box.isHidden()
    assert fake_deepseek.requests == []


def test_page_without_key_sends_nothing(loop, make_page, fake_deepseek):
    page = make_page(key="")
    send(loop, page, "2 leads")
    assert fake_deepseek.requests == [] and "chave" in page.ai.status.text()
    assert page.prompt.toPlainText() == "2 leads"


@pytest.mark.parametrize(
    "status,reply,expected",
    [(500, "", "erro 500"), (200, "não é json", "JSON válido"), (200, "[1]", "formato esperado")],
)
def test_page_errors_keep_prompt(loop, make_page, fake_deepseek, status, reply, expected):
    page = make_page()
    fake_deepseek.status, fake_deepseek.reply = status, reply
    send(loop, page, "2 leads")
    assert expected in page.ai.status.text()
    assert page.prompt.toPlainText() == "2 leads" and page.ai.run_button.isEnabled()
    assert not page.conversation.records and len(fake_deepseek.requests) == 1


def test_reply_without_fields_keeps_the_current_set(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = answer(quantidade=5)
    send(loop, page, "5 clientes")
    before = page.conversation.records
    fake_deepseek.reply = answer([], mensagem="Só gero dados.")
    send(loop, page, "conte uma piada")
    assert page.conversation.records is before and page.table.rowCount() == 5
    assert "o conjunto anterior foi mantido" in page.ai.status.text()
    assert "Só gero dados." in page.ai.status.text()


def test_saved_schema_gives_the_same_data_without_a_key(
    loop, make_page, fake_deepseek, tmp_path, monkeypatch
):
    page = make_page()
    page.seed.setText("7")
    fake_deepseek.reply = answer(quantidade=300)
    send(loop, page, "300 clientes")
    before, shown = page.conversation.records, page.schema_view.toPlainText()
    assert '"semente": 7' in shown and '"quantidade": 300' in shown and '"email"' in shown
    target = tmp_path / "esquema.json"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: str(target))
    page.save_schema_button.click()
    assert target.read_text("utf-8") == shown

    page.reset()
    assert not page.schema_view.toPlainText() and not page.save_schema_button.isEnabled()
    other = make_page(key="")
    monkeypatch.setattr(dialogs, "ask_open_paths", lambda *a, **k: [target])
    for current in (page, other):
        current.count.setText("5")  # valem a quantidade e a semente do arquivo
        current.open_button.click()
        finish(loop, current)
        assert current.conversation.records == before and not current.count.text()
        assert "esquema.json" in current.schema_status.text()
    assert len(fake_deepseek.requests) == 1

    # O ajuste continua a partir do esquema aberto.
    fake_deepseek.reply = answer([*FIELDS, {"nome": "uf", "tipo": "uf"}])
    send(loop, page, "adicione a uf")
    assert [r["email"] for r in page.conversation.records] == [r["email"] for r in before]


def test_canceled_save_leaves_nothing_behind(loop, make_page, fake_deepseek, monkeypatch):
    page = make_page()
    fake_deepseek.reply = REPLY
    send(loop, page, "2 leads")
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *a, **k: "")
    page.save_schema_button.click()
    assert page.ctx.app.trash.count_pending() == 0 and page.schema_status.isHidden()


@pytest.mark.parametrize(
    "content,expected",
    [
        (b"[", "JSON válido"),
        (b"\xff\xfe\x00", "UTF-8"),
        (b" " * 1_000_001, "1 MB"),
        (b'{"campos": []}', ""),
        (None, "ler o arquivo"),
    ],
    ids=["json", "codificacao", "tamanho", "sem-campos", "ausente"],
)
def test_bad_schema_file_keeps_the_current_set(
    loop, make_page, fake_deepseek, tmp_path, content, expected
):
    page = make_page()
    fake_deepseek.reply = REPLY
    send(loop, page, "2 leads")
    before = page.conversation.records
    path = tmp_path / "esquema.json"
    if content is not None:
        path.write_bytes(content)
    page.open_schema(path)
    finish(loop, page)
    assert expected in page.status.text() and page.status.property("level") == "error"
    assert page.conversation.records is before


def test_adjusted_set_warns_that_the_schema_is_not_enough(loop, make_page, fake_deepseek):
    page = make_page()
    fake_deepseek.reply = answer(FIELDS[:2], quantidade=5)
    send(loop, page, "5 clientes")
    assert page.schema_note.isHidden()
    fake_deepseek.reply = answer(FIELDS[:2], quantidade=8)
    send(loop, page, "mais 3")
    assert "manter" not in page.schema_view.toPlainText()  # sem o conjunto anterior, não vale
    assert "não os repete" in page.schema_note.text() and not page.schema_note.isHidden()
    page.generate_again()
    finish(loop, page)
    assert page.schema_note.isHidden()


def test_params_only_fill_the_screen(make_page, fake_deepseek):
    page = make_page()
    page.apply_params({"cenario": "leads", "quantidade": 1000, "formato": "csv"})
    assert page.count.text() == "1000" and page.format.currentData() == "csv"
    for bad in (0, 10_001, True, "50", None):
        page.apply_params({"quantidade": bad})
        assert page.count.text() == "1000"
    assert fake_deepseek.requests == [] and page.ai.preview_box.isHidden()
