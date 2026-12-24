import asyncio
import json

import pytest

from featherbox_kit.ai import AIError
from featherbox_kit.qt import dialogs
from featherbox_kit.qt.host import StandaloneContext

from .. import logic
from ..ui import ReviewSentimentPage
from .test_logic import REPLY, TEXT, Classifier, label, numbered


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    yield loop
    loop.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def make_page(qtbot, make_services, fake_deepseek):
    def factory(key="chave-de-teste"):
        services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key=key)
        ctx = services.tool_context("review_sentiment")
        page = services.registry.page_class("review_sentiment")(ctx)
        qtbot.addWidget(page)
        return page

    return factory


@pytest.fixture
def local_page(qtbot, loop):
    """Tela fora do app, com uma IA de mentira."""
    contexts = []

    def factory(client=None):
        context = StandaloneContext("review_sentiment", ai=client or Classifier())
        contexts.append(context)
        page = ReviewSentimentPage(context)
        qtbot.addWidget(page)
        return page

    yield factory
    for context in contexts:
        context.close()


def wait(loop, task):
    loop.run_until_complete(asyncio.wait([task]))


def send(loop, page, action="review"):
    wait(loop, getattr(page, action)())
    wait(loop, page.ai.send_now())


@pytest.fixture
def csv_file(tmp_path):
    def factory(text, name="dados.csv"):
        path = tmp_path / name
        path.write_bytes(text.encode("cp1252"))
        return path

    return factory


def lines(total):
    return "id;comentario\r\n" + "".join(f"{n};{t}\r\n" for n, t in enumerate(numbered(total), 1))


# -- texto colado --------------------------------------------------------------
def test_page_sends_only_after_the_second_click(loop, make_page, fake_deepseek):
    page = make_page()
    labels = dict.fromkeys("123", "neutro")
    fake_deepseek.reply = json.dumps({**REPLY, "classificacao": labels})
    page.apply_params({"reviews": TEXT})
    assert "3 comentário" in page.counter.text()
    wait(loop, page.review())
    assert not fake_deepseek.requests and not page.ai.preview_box.isHidden()
    assert "Custo da entrada: " in page.ai.summary.text()
    wait(loop, page.ai.send_now())
    assert fake_deepseek.requests[0]["model"] == "deepseek-flash"
    assert "Revisar embalagem" in page.output.toPlainText()
    assert not page.result_card.isHidden() and page.status.text() == "Concluído."
    assert page.complete_button.isHidden()


@pytest.mark.parametrize(
    "key,status,reply,expected",
    [("", 200, "{}", "chave"), ("k", 500, "{}", "500"), ("k", 200, "x", "JSON")],
)
def test_page_errors(loop, make_page, fake_deepseek, key, status, reply, expected):
    page = make_page(key)
    fake_deepseek.status, fake_deepseek.reply = status, reply
    page.input.setPlainText(TEXT)
    send(loop, page)
    assert expected in page.ai.status.text()
    assert page.ai.run_button.isEnabled() and page.result_card.isHidden()


def test_bad_input_shows_the_reason_and_sends_nothing(loop, local_page):
    client = Classifier()
    page = local_page(client)
    wait(loop, page.review())
    assert "Cole ao menos um" in page.ai.status.text() and page.ai.run_button.isEnabled()
    assert page.ai.send_now() is None and not client.sent


@pytest.mark.parametrize("masked", [True, False])
def test_what_goes_is_exactly_the_preview(loop, make_page, fake_deepseek, masked):
    page = make_page()
    page.ai.mask_box.setChecked(masked)
    page.input.setPlainText("\n".join(f"nota {n}, ana{n}@exemplo.com" for n in range(150)))
    labels = {str(n): "neutro" for n in range(1, 101)}
    fake_deepseek.reply = json.dumps({"resumo": "r", "classificacao": labels})
    wait(loop, page.review())
    shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    wait(loop, page.ai.send_now())
    first, second = (request["messages"] for request in fake_deepseek.requests)
    assert shown == (
        f"--- Pedido 1 de 2 ---\n{first[1]['content']}\n\n"
        f"--- Pedido 2 de 2 ---\n{second[1]['content']}"
    )
    assert instructions == first[0]["content"]
    assert first[0] == second[0] and [m["role"] for m in first] == ["system", "user"]
    assert ("ana7@exemplo.com" in shown) is not masked


def test_changing_the_input_drops_the_preview_even_while_it_is_built(loop, local_page):
    client = Classifier()
    page = local_page(client)
    page.input.setPlainText("nota 1")
    wait(loop, page.review())
    page.input.setPlainText("nota 2")
    assert page.ai.preview_box.isHidden() and page.ai.send_now() is None
    task = page.review()
    page.input.setPlainText("nota 3")
    wait(loop, task)
    assert page.ai.preview_box.isHidden() and page.ai.run_button.isEnabled()
    assert page.ai.status.isHidden() and not client.sent


# -- CSV -----------------------------------------------------------------------
def test_csv_shows_columns_and_sample_and_sends_nothing(loop, local_page, csv_file):
    client = Classifier()
    page = local_page(client)
    path = csv_file("nome;comentario;obs\r\nAna;Não gostei 1;\r\nBia;Ótimo 2;sim\r\nCaio;;\r\n")
    wait(loop, page.open_file(path))
    assert [page.column.itemText(i) for i in range(3)] == ["nome", "comentario", "obs"]
    assert page.column.currentIndex() == 1 and page.sample.item(0, 1).text() == "Não gostei 1"
    assert "2 comentário(s)" in page.counter.text() and "1 linha(s) sem" in page.counter.text()
    assert "Windows-1252" in page.file_status.text() and page.input.isHidden()
    wait(loop, page.review())
    assert "Ana" not in page.ai.preview.toPlainText()
    page.column.setCurrentIndex(2)
    assert "1 comentário(s)" in page.counter.text() and page.ai.preview_box.isHidden()
    assert not client.sent
    page.close_file()
    assert not page.input.isHidden() and page.table is None


def test_header_box_reads_the_file_again(loop, local_page, csv_file):
    page = local_page()
    wait(loop, page.open_file(csv_file("so um comentario 1")))
    assert "cabeçalho" in page.file_status.text() and page.table is None
    page.header.setChecked(False)
    while page.table is None:
        loop.run_until_complete(asyncio.sleep(0.01))
    assert "1 comentário(s)" in page.counter.text()


def test_unreadable_csv_shows_the_reason(loop, local_page, tmp_path):
    page = local_page()
    (tmp_path / "x.csv").write_bytes(b"\x00")
    wait(loop, page.open_file(tmp_path / "x.csv"))
    assert "binário" in page.file_status.text() and page.file_box.isHidden()
    wait(loop, page.open_file(tmp_path / "sumiu.csv"))
    assert "Não foi possível ler" in page.file_status.text()


# -- completar -----------------------------------------------------------------
def test_cancelling_keeps_the_partial_and_completing_asks_only_the_rest(loop, local_page, csv_file):
    class Slow(Classifier):
        async def chat(self, messages, **options):
            if len(self.sent) == 1:
                page.ai.cancel_button.click()
                await asyncio.sleep(5)
            return await super().chat(messages, **options)

    page = local_page(Slow())
    wait(loop, page.open_file(csv_file(lines(230))))
    send(loop, page)
    assert page.complete_button.text() == "Completar os que faltam (130)"
    assert not page.complete_button.isHidden()
    assert "Análise parcial: 130 de 230" in page.status.text()
    assert "Cancelado" in page.ai.status.text()

    page.ctx._ai = again = Classifier()
    page.close_file()  # a entrada mudou; completar continua valendo para a análise da tela
    send(loop, page, "complete")
    report = page.current.report
    assert report.labels == tuple(map(label, numbered(230))) and len(again.sent) == 2
    assert "comentário 100\n" not in again.sent[0][1]["content"]
    assert page.complete_button.isHidden() and page.origin.text() == "Arquivo: dados.csv"


def test_failed_batch_is_shown_and_an_empty_completion_loses_nothing(loop, local_page):
    page = local_page(Classifier({2: AIError("Sem saldo.")}))
    page.input.setPlainText("\n".join(numbered(120)))
    send(loop, page)
    assert "Sem saldo." in page.warnings.text() and page.current.report.missing[0] == 101
    before = page.current.report.labels
    page.ctx._ai = Classifier({1: AIError("Ainda sem saldo.")})
    send(loop, page, "complete")
    assert page.current.report.labels == before and "Ainda sem" in page.warnings.text()


def test_unexpected_error_keeps_the_partial(loop, local_page):
    page = local_page(Classifier({2: RuntimeError("defeito")}))
    page.input.setPlainText("\n".join(numbered(120)))
    send(loop, page)
    assert "Não foi possível concluir" in page.ai.status.text()
    assert "Análise parcial: 20 de 120" in page.status.text()


@pytest.mark.parametrize("masked", [True, False])
def test_summary_goes_only_after_its_own_preview_and_click(loop, local_page, masked):
    client = Classifier()
    page = local_page(client)
    page.ctx.ai_model = "deepseek-flash"
    page.ai.mask_box.setChecked(masked)
    page.input.setPlainText("\n".join(numbered(120)))
    send(loop, page)
    assert len(client.sent) == 2 and page.status.text() == "Concluído."
    assert "Entrega (120 menção(ões))" in page.output.toPlainText()
    assert page.complete_button.isHidden() and not page.summary_button.isHidden()
    theme = logic.Theme("Falar com ana@exemplo.com", (3,))
    report = page.current.report
    page.current.report = logic.replace(report, positives=(*report.positives, theme))
    wait(loop, page.summarize())
    shown, instructions = page.ai.preview.toPlainText(), page.ai.instructions.toPlainText()
    assert len(client.sent) == 2 and "Custo da entrada: " in page.ai.summary.text()
    assert ("ana@exemplo.com" in shown) is not masked and "comentário 1" not in shown
    wait(loop, page.ai.send_now())
    assert [m["content"] for m in client.sent[2]] == [instructions, shown]
    assert len(client.sent) == 3 and "Resumo geral." in page.output.toPlainText()
    assert page.summary_button.isHidden()


# -- exportar ------------------------------------------------------------------
def test_export_goes_through_the_temporary_area_and_save(
    loop, local_page, csv_file, tmp_path, monkeypatch
):
    page = local_page()
    wait(loop, page.open_file(csv_file("id;comentario\r\n1;=nota 1\r\n2;\r\n3;nota 2\r\n")))
    send(loop, page)
    assert not page.save_button.isEnabled()
    wait(loop, page.export_file())
    assert page.save_button.isEnabled() and "ainda não salvo" in page.export_status.text()
    target = tmp_path / "saida.csv"
    monkeypatch.setattr(dialogs, "ask_save_path", lambda *args, **options: target)
    page.save_button.click()
    assert target.read_bytes().decode("utf-8-sig").splitlines() == [
        "id;comentario;sentimento;temas",
        "1;'=nota 1;neutro;Entrega",
        "2;;sem classificação;",
        "3;nota 2;negativo;Entrega",
    ]


def test_closing_the_page_drops_the_work(loop, local_page):
    page = local_page()
    page.input.setPlainText("nota 1")
    send(loop, page)
    assert "neutro: 1 (100%)" in page.output.toPlainText()
    task = page.review()
    page.shutdown()
    wait(loop, task)
    assert page.ai.preview_box.isHidden()
