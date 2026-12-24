"""Busca inteligente: camada local, validação, IA (sempre simulada) e download do modelo.

Nenhum teste usa o modelo real, rede externa ou chave real. Para validar o modelo de verdade,
aponte FEATHERBOX_TESTE_MODELO para uma pasta com model.onnx e sentencepiece.bpe.model.
"""

import asyncio
import hashlib
import io
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from dataclasses import replace
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from featherbox.core import search_model
from featherbox.core.params import validate_params
from featherbox.core.registry import ToolRegistry
from featherbox.core.search import match, search_tools, tool_fields, wants_config
from featherbox.core.smart_search import SmartSearch, tool_passages
from featherbox.core.tooldata import ToolData
from featherbox.services import search_ai
from featherbox.services.deepseek import DeepSeekClient, DeepSeekError

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ToolRegistry().manifests

# Vetores falsos: cada eixo é um assunto.
_TOPICS = (("ping", "uptime"), ("qr",), ("acordad", "dormir"), ("faxina", "winget"))


class FakeEncoder:
    def __init__(self, folder=None):
        self.texts = []

    def encode(self, texts):
        self.texts.extend(texts)
        result = []
        for text in texts:
            low = text.casefold()
            vector = [1.0 if any(w in low for w in words) else 0.0 for words in _TOPICS]
            if "manter o servidor sem dormir" in low:
                vector = [1.0, 0.0, 0.0, 0.0]
            other = 1.0 if not any(vector) else 0.0
            vector.append(other)
            length = sum(v * v for v in vector) ** 0.5
            result.append([v / length for v in vector])
        return result


def fake_spec(**changes):
    files = (search_model.ModelFile("model.onnx", "m.bin", 3, hashlib.sha256(b"abc").hexdigest()),)
    base = search_model.ModelSpec("falso@1", "repo/falso", "rev", len(_TOPICS) + 1, files)
    return replace(base, **changes)


def make_search(services, encoder=FakeEncoder, installed=True, **spec):
    search = SmartSearch(
        services.db,
        services.cipher,
        services.registry,
        services.paths.models,
        spec=fake_spec(**spec),
        encoder_factory=encoder,
    )
    services.__dict__["search"] = search
    if installed:
        search.folder.mkdir(parents=True, exist_ok=True)
        (search.folder / "model.onnx").write_bytes(b"abc")
    return search


def add_snippet(services, title, content, description="", tags=()):
    data = ToolData(services.db, services.cipher, "snippets")
    return data.add(
        "snippets",
        {
            "title": title,
            "content": content,
            "kind": "powershell",
            "tags": list(tags),
            "description": description,
        },
    )


# -- texto -------------------------------------------------------------------
@pytest.mark.parametrize(
    "query",
    [
        "mp4 pra mp3",
        "png -> ico",
        "converter foto para pdf",
        "traduzir para inglês",
        "resumir https://example.com/artigo",
        "redimensionar fotos para 800px",
        "paleta com 6 cores",
        'qr com "olá mundo"',
        "corrigir: nois vai",
    ],
)
def test_wants_config(query):
    assert wants_config(query)


@pytest.mark.parametrize(
    "query",
    ["transcrever áudio", "qr", "quero formatar um texto", "ping", "passar fala para texto"],
)
def test_simple_query_does_not_want_config(query):
    assert not wants_config(query)


def test_natural_language_match_ignores_filler_words():
    proofreader = MANIFESTS["proofreader"]
    found = match(tool_fields(proofreader), "eu quero formatar um texto")
    assert found.coverage == 1 and found.strong
    assert match(tool_fields(proofreader), "zzzz-nada").coverage == 0
    assert search_tools(MANIFESTS.values(), "zzzz-nada") == []


def test_textual_mode_without_model(services):
    search = services.search
    assert not search.semantic_ready
    analysis = search.analyze("transcrever áudio", semantic=True)
    assert analysis.target.tool_id == "transcricao" and not analysis.semantic
    assert not analysis.wants_config
    ambiguous = search.analyze("pdf")
    assert ambiguous.target is None and "pdf_split_merge" in ambiguous.tools
    nothing = search.analyze("zzzz qwerty")
    assert nothing.target is None and nothing.tools == () and nothing.snippets == ()
    assert search.analyze("   ").target is None


def test_snippets_are_found_and_only_prefill_the_search(services):
    add_snippet(services, "Proxy reverso nginx", "proxy_pass http://app;", tags=["nginx"])
    analysis = services.search.analyze("nginx")
    assert [hit.title for hit in analysis.snippets] == ["Proxy reverso nginx"]
    assert analysis.target.tool_id == "snippets"
    assert analysis.target.params == {"busca": "Proxy reverso nginx"}


# -- semântica ----------------------------------------------------------------
@pytest.mark.parametrize("with_vss", [True, False])
def test_meaning_finds_what_words_do_not(services, monkeypatch, with_vss):
    if not with_vss:
        monkeypatch.setattr(services.db, "load_vss", lambda: False)
    search = make_search(services)
    query = "manter o servidor sem dormir"
    assert search.analyze(query).target is None
    analysis = search.analyze(query, semantic=True)
    assert analysis.semantic and analysis.tools[0] == "ping"
    assert analysis.target.tool_id == "ping"
    search.release()
    assert not search.loaded


def test_only_tool_vectors_are_persisted_and_index_follows_changes(services):
    item = add_snippet(services, "Faxina", "winget upgrade --all", "segredo-do-comando")
    created = []

    def factory(folder):
        created.append(FakeEncoder())
        return created[-1]

    search = make_search(services, factory)
    search.index()
    expected = sum(len(tool_passages(m)) for m in services.registry.manifests.values())

    def stored():
        return services.db.execute("SELECT owner FROM embeddings")

    assert len(stored()) == expected  # nenhum vetor de snippet vai para o disco
    assert any("segredo-do-comando" in t for t in created[0].texts)
    assert search.analyze("faxina winget", semantic=True).snippets[0].item_id == item

    count = len(created[0].texts)
    search.analyze("outra coisa", semantic=True)
    assert len(created[0].texts) == count + 1  # só a consulta: índice reaproveitado

    ToolData(services.db, services.cipher, "snippets").remove("snippets", item)
    assert search.analyze("faxina winget", semantic=True).snippets == ()

    services.db.execute("INSERT INTO embeddings VALUES ('sumiu', '0:x', 'falso@1', [1.0])")
    services.db.execute("INSERT INTO embeddings VALUES ('ping', '0:x', 'modelo-antigo', [1.0])")
    search.release()
    search.index()  # vetores já gravados não são recalculados
    assert created[-1].texts == []
    assert len(stored()) == expected

    search.remove_model()
    assert not search.model_installed and stored() == []


def test_idle_release_and_broken_model_fall_back_to_text(services):
    search = make_search(services)
    search.index()
    assert search.loaded
    search._expire()
    assert not search.loaded

    def broken(folder):
        raise RuntimeError("arquivo ruim")

    search = make_search(services, broken)
    analysis = search.analyze("transcrever áudio", semantic=True)
    assert not analysis.semantic and analysis.warning
    assert analysis.target.tool_id == "transcricao"


def test_missing_libraries_disable_the_model(services, monkeypatch):
    search = services.search
    monkeypatch.setattr(search_model, "missing_modules", lambda: ["onnxruntime"])
    assert search.missing_modules() == ["onnxruntime"] and not search.semantic_ready


def test_indexing_loads_nothing_heavy_at_boot(tmp_path):
    code = textwrap.dedent(
        """
        import sys
        from featherbox.core.context import create_services
        from conftest import FakeProtector, make_env
        services = create_services(sys.argv[1], protector=FakeProtector(), env=make_env())
        services.search.analyze("transcrever áudio")
        heavy = [m for m in ("numpy", "onnxruntime", "sentencepiece", "httpx") if m in sys.modules]
        services.shutdown()
        assert not heavy, heavy
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(
    not os.environ.get("FEATHERBOX_TESTE_MODELO"), reason="modelo real não informado"
)
def test_real_model(services):
    folder = Path(os.environ["FEATHERBOX_TESTE_MODELO"])
    search = SmartSearch(services.db, services.cipher, services.registry, folder.parent)
    search.folder = folder
    assert search.semantic_ready
    analysis = search.analyze("pegar as cores de uma imagem", semantic=True)
    assert analysis.semantic and analysis.tools[0] == "color_palette"
    search.release()


# -- download do modelo -------------------------------------------------------
@pytest.fixture
def file_server(tmp_path):
    folder = tmp_path / "remoto" / "repo" / "falso" / "resolve" / "rev"
    folder.mkdir(parents=True)
    (folder / "m.bin").write_bytes(b"abc")

    class Quiet(SimpleHTTPRequestHandler):
        def send_head(self):
            """Fecha o arquivo antes de responder: aberto, o Windows não deixa o teste apagá-lo."""
            source = super().send_head()
            if source is None:
                return None
            with source:
                return io.BytesIO(source.read())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path / "remoto"))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", folder
    server.shutdown()
    server.server_close()


def test_model_download_verifies_hash(services, file_server):
    url, remote = file_server
    search = make_search(services, installed=False, base_url=url)
    assert not search.model_installed
    search.download()
    assert search.model_installed and search.progress.percent == 100

    search.remove_model()
    (remote / "m.bin").write_bytes(b"xyz")
    with pytest.raises(search_model.ModelError, match="corrompido"):
        search.download()
    assert not search.model_installed and list(search.folder.iterdir()) == []

    (remote / "m.bin").unlink()
    with pytest.raises(search_model.ModelError, match="404"):
        search.download()
    assert not search.downloading


def test_model_download_can_be_cancelled(tmp_path, file_server):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(search_model.DownloadCancelled):
        search_model.download(
            tmp_path / "m", fake_spec(base_url=file_server[0]), search_model.Progress(), cancel
        )
    assert list((tmp_path / "m").iterdir()) == []


def test_pinned_model():
    spec = search_model.E5_SMALL
    assert len(spec.revision) == 40 and all(len(f.sha256) == 64 for f in spec.files)
    assert spec.url(spec.files[0]).startswith("https://huggingface.co/intfloat/")


# -- parâmetros ----------------------------------------------------------------
def test_params_are_validated_against_the_manifest():
    accepted, rejected = validate_params(
        MANIFESTS["qr_code"],
        {"texto": "  abc ", "formato": "SVG", "comando": "del /s", "vazio": ""},
    )
    assert accepted == {"texto": "abc", "formato": "svg"} and rejected == ["comando"]
    minutes = MANIFESTS["pitch_outline"]
    assert validate_params(minutes, {"minutos": "15"})[0] == {"minutos": 15}
    for bad in (True, 1.5, 10**12, "muitos", float("nan"), [1]):
        assert validate_params(minutes, {"minutos": bad}) == ({}, ["minutos"])
    assert validate_params(MANIFESTS["qr_code"], {"formato": "exe"})[0] == {}
    assert validate_params(MANIFESTS["qr_code"], {"texto": "a\x00b"})[0] == {}
    assert validate_params(MANIFESTS["qr_code"], {"texto": "x" * 5000})[0] == {}
    assert validate_params(MANIFESTS["qr_code"], ["texto"]) == ({}, [])
    assert validate_params(MANIFESTS["snippets"], {"rodar": "format c:"})[0] == {}


@pytest.mark.parametrize(
    "value,accepted",
    [
        ("https://exemplo.com.br/saude", True),
        ("https://Exemplo.com.br/saude/", True),
        ("http://exemplo.com.br/saude", False),  # a pessoa pediu https
        ("https://exemplo.com", False),  # começo do que foi digitado: outro servidor
        ("https://lo.com.br/saude", False),  # fim do que foi digitado
        ("https://exemplo.com.br/s", False),
        ("https://painel.test", True),  # digitado sem o esquema
        ("http://painel.test/", True),
        ("https://ainel.test", False),
    ],
)
def test_address_is_the_whole_word_the_user_typed(value, accepted):
    query = "monitorar (https://exemplo.com.br/saude), e também painel.test."
    found = validate_params(MANIFESTS["ping"], {"url": value}, query)[0]
    assert found == ({"url": value} if accepted else {})


def test_addresses_must_come_from_the_user():
    ping = MANIFESTS["ping"]
    query = "monitorar https://example.com/saude"
    good = {"url": "https://example.com/saude"}
    assert validate_params(ping, good, query)[0] == good
    for url in ("https://evil.example.net/", "file:///c:/x", "javascript:alert(1)"):
        assert validate_params(ping, {"url": url}, query)[0] == {}


# -- IA ------------------------------------------------------------------------
def client_for(fake):
    return DeepSeekClient(lambda: "chave-de-teste", base_url=fake.url)


def test_route_sends_only_query_and_manifests(services, fake_deepseek):
    add_snippet(services, "Privado", "token-super-secreto")
    fake_deepseek.reply = json.dumps(
        {
            "ferramenta": "conversor",
            "parametros": {"origem": "mp4", "destino": "mp3", "inventado": 1},
            "motivo": "converte vídeo em áudio",
        }
    )
    route = asyncio.run(search_ai.route(client_for(fake_deepseek), MANIFESTS, "mp4 pra mp3"))
    assert route.tool_id == "conversor"
    assert route.params == {"origem": "mp4", "destino": "mp3"}
    assert route.rejected == ("inventado",)
    request = fake_deepseek.requests[0]
    assert request["model"] == "deepseek-flash"
    assert request["response_format"] == {"type": "json_object"}
    sent = json.loads(request["messages"][1]["content"])
    assert sent["pedido"] == "mp4 pra mp3"
    assert {t["id"] for t in sent["ferramentas"]} == set(MANIFESTS)
    assert {"nome", "descricao", "output_types", "params"} <= set(sent["ferramentas"][0])
    assert "token-super-secreto" not in json.dumps(request)


@pytest.mark.parametrize(
    "reply", ["isto não é json", "[]", '{"x": 1}', '{"ferramenta": "formatar_disco"}']
)
def test_route_rejects_bad_replies(fake_deepseek, reply):
    fake_deepseek.reply = reply
    with pytest.raises(DeepSeekError):
        asyncio.run(search_ai.route(client_for(fake_deepseek), MANIFESTS, "algo"))


def test_route_without_tool_and_long_query(fake_deepseek):
    fake_deepseek.reply = '{"ferramenta": null, "motivo": "nada serve"}'
    client = client_for(fake_deepseek)
    route = asyncio.run(search_ai.route(client, MANIFESTS, "pedir pizza"))
    assert route.tool_id is None and route.reason == "nada serve"
    with pytest.raises(DeepSeekError):
        asyncio.run(search_ai.route(client, MANIFESTS, "x" * 3000))
    assert len(fake_deepseek.requests) == 1


@pytest.mark.parametrize("ask", [partial(search_ai.route, manifests=MANIFESTS), search_ai.plan])
@pytest.mark.parametrize(
    "secret",
    [
        "senha: Inventada-Qx71!",
        "senha: abcdef",
        "sk-abcdef123456",
        "GOCSPX-" + "abc123def",
        "1//0abcdefghijk",
        "bearer abcdefgh1",
        "code: 4/0AbCdEfGh",
        "code: AbCdEfGh",
        "code: senha: abcdef",
        "ghp_" + "a1B2" * 9,
        "AKIA" + "ABCD" * 4,
        "https://ana:segredo9@exemplo.test",
    ],
)
def test_phrase_with_a_password_is_not_sent(fake_deepseek, ask, secret):
    with pytest.raises(DeepSeekError, match="não foi enviada.*de novo") as refused:
        asyncio.run(ask(client_for(fake_deepseek), query=f"abrir com {secret}"))
    assert not fake_deepseek.requests and secret not in str(refused.value)


@pytest.mark.parametrize(
    "phrase",
    ["code: formatar json", "VS Code: Explicar uma função", "gerar senha", "trocar a senha do zip"],
)
def test_common_phrases_are_sent(fake_deepseek, phrase):
    fake_deepseek.reply = '{"ferramenta": null, "motivo": "x"}'
    asyncio.run(search_ai.route(client_for(fake_deepseek), MANIFESTS, phrase))
    assert len(fake_deepseek.requests) == 1


def test_plan(fake_deepseek):
    fake_deepseek.reply = json.dumps(
        {"nome": "OCR\nfalso", "funcao": "lê texto", "entrada": "imagem", "categoria": "Outra"}
    )
    plan = asyncio.run(search_ai.plan(client_for(fake_deepseek), "ler texto de print"))
    text = plan.markdown()
    assert "- Nome: OCR falso" in text and "- Entrada: imagem" in text
    assert "(escolher:" in text and "docs/NOVA-FERRAMENTA.md" in text
    assert "ler texto de print" in search_ai.local_plan("ler texto de print").markdown()


# -- tela ------------------------------------------------------------------------
@pytest.fixture
def loop():
    result = asyncio.new_event_loop()
    asyncio.set_event_loop(result)
    yield result
    result.close()
    asyncio.set_event_loop(None)


@pytest.fixture
def open_window(qtbot, loop):
    from featherbox.services.backup import AutoBackup, BackupManager
    from featherbox.ui.main_window import MainWindow

    created = []

    def factory(services):
        services.settings.update(login_enabled=False)
        window = MainWindow(services, AutoBackup(BackupManager(services)))
        window.allow_close = True
        qtbot.addWidget(window)
        created.append(window)
        return window

    yield factory
    for window in created:
        window.shutdown()


def drain(loop, services):
    async def wait():
        for _ in range(1000):
            await asyncio.sleep(0.01)
            if not services._tasks:
                return
        raise AssertionError("tarefas não terminaram")

    loop.run_until_complete(wait())


@pytest.fixture
def ai_services(make_services, fake_deepseek):
    return make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-de-teste")


def ask(home, query):
    home.search.setText(query)
    home.submit()


def test_obvious_query_opens_without_api(open_window, ai_services, fake_deepseek, loop):
    window = open_window(ai_services)
    home = window.open_home()
    home.search.setText("transcrever áudio")
    assert fake_deepseek.requests == []  # digitar nunca envia nada
    home.search.setText("gerador de qr code")
    home.submit()
    assert "tool:qr_code" in window.pages and fake_deepseek.requests == []


def test_configuration_query_opens_prefilled(open_window, ai_services, fake_deepseek, loop):
    fake_deepseek.reply = json.dumps(
        {"ferramenta": "qr_code", "parametros": {"texto": "abc", "formato": "svg"}}
    )
    window = open_window(ai_services)
    home = window.open_home()
    ask(home, 'qr em svg com "abc"')
    assert home.panel.busy
    home.submit()  # Enter repetido não duplica o envio
    drain(loop, ai_services)
    page = window.pages["tool:qr_code"].widget()
    assert page.text.toPlainText() == "abc" and page.format.currentData() == "svg"
    assert len(fake_deepseek.requests) == 1
    window.open_home()
    home.submit()  # mesma frase: reaproveita a resposta
    assert len(fake_deepseek.requests) == 1


def test_changed_query_or_screen_discards_answer(open_window, ai_services, fake_deepseek, loop):
    fake_deepseek.reply = '{"ferramenta": "qr_code", "parametros": {}}'
    window = open_window(ai_services)
    window.show()
    home = window.open_home()
    ask(home, "mp4 pra mp3")
    home.search.setText("outra")
    drain(loop, ai_services)
    assert "tool:qr_code" not in window.pages

    ask(home, "png pra ico")
    window.open_trash()
    drain(loop, ai_services)
    assert "tool:qr_code" not in window.pages and not home.panel.busy


def test_no_tool_offers_plan_to_copy(open_window, ai_services, fake_deepseek, loop):
    from PySide6.QtGui import QGuiApplication

    fake_deepseek.reply = '{"ferramenta": null, "motivo": "não há"}'
    window = open_window(ai_services)
    home = window.open_home()
    ask(home, "pedir uma pizza xyz")
    drain(loop, ai_services)
    panel = home.panel
    assert "Nenhuma ferramenta" in panel.status.text() and not panel.plan_button.isHidden()
    fake_deepseek.reply = json.dumps({"nome": "Pizza", "categoria": "Produtividade"})
    panel.make_plan()
    drain(loop, ai_services)
    assert "Pizza" in panel.plan_text.toPlainText() and not panel.plan_card.isHidden()
    panel.copy_plan()
    assert "Mini-spec" in QGuiApplication.clipboard().text()
    home.search.setText("outra frase")
    assert panel.plan_card.isHidden()


def test_without_key_suggests_locally(open_window, services, loop):
    window = open_window(services)
    home = window.open_home()
    ask(home, "converter foto para pdf")
    assert "Sem chave" in home.panel.status.text()
    assert not [k for k in window.pages if k.startswith("tool:")]
    home.submit()
    assert [k for k in window.pages if k.startswith("tool:")]

    window.open_home()
    ask(home, "zzzz qwerty")
    assert not home.panel.plan_button.isHidden()
    home.panel.make_plan()
    assert "zzzz qwerty" in home.panel.plan_text.toPlainText()


def test_api_error_keeps_local_suggestions(open_window, ai_services, fake_deepseek, loop):
    fake_deepseek.status = 401
    window = open_window(ai_services)
    home = window.open_home()
    ask(home, "converter foto para pdf")
    drain(loop, ai_services)
    assert "inválida" in home.panel.status.text() and home.visible_ids()
    assert home.panel.plan_button.isHidden()  # há ferramenta local clara

    home.search.setText("editar pdf escaneado")
    home.submit()
    drain(loop, ai_services)
    assert not home.panel.plan_button.isHidden()
    home.panel.make_plan()  # a IA continua fora: cai no esqueleto local
    drain(loop, ai_services)
    assert "editar pdf escaneado" in home.panel.plan_text.toPlainText()


def test_snippet_result_never_runs(open_window, ai_services, fake_deepseek, loop):
    add_snippet(ai_services, "Apagar temporários", "Remove-Item $env:TEMP\\* -Recurse")
    window = open_window(ai_services)
    home = window.open_home()
    home.search.setText("apagar temporários")
    assert [c.accessibleName() for c in home.snippet_cards] == ["Apagar temporários"]
    home.snippet_cards[0].click()
    page = window.pages["tool:snippets"].widget()
    assert page.search.text() == "Apagar temporários"
    assert page.dialog is None and fake_deepseek.requests == []

    window.open_home()
    fake_deepseek.reply = json.dumps(
        {"ferramenta": "snippets", "parametros": {"busca": "temp", "rodar": True}}
    )
    ask(home, "rodar: apagar temp")
    drain(loop, ai_services)
    assert page.search.text() == "temp" and page.dialog is None
    assert len(fake_deepseek.requests) == 1  # só o roteamento; nenhuma revisão nem execução


def test_semantic_results_in_home(open_window, services, loop):
    make_search(services)
    window = open_window(services)
    home = window.open_home()
    home.search.setText("manter o servidor sem dormir")
    home.run_semantic()
    drain(loop, services)
    assert home.visible_ids()[0] == "ping"
    home.submit()
    drain(loop, services)
    assert "tool:ping" in window.pages


def test_model_is_downloaded_only_on_click(open_window, services, file_server, loop, monkeypatch):
    from featherbox.ui import dialogs

    search = make_search(services, installed=False, base_url=file_server[0])
    window = open_window(services)
    home = window.open_home()
    home.search.setText("qr")
    home.submit()
    assert not search.model_installed
    home.search.clear()
    bar = home.model_bar
    assert not bar.download_button.isHidden() and bar.remove_button.isHidden()
    bar.download_button.click()
    drain(loop, services)
    assert search.model_installed and search.loaded  # indexado logo após baixar
    assert bar.download_button.isHidden() and not bar.remove_button.isHidden()
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    bar.remove()
    assert not search.model_installed and not search.loaded


def test_theme_change_recreates_home(open_window, services, loop):
    window = open_window(services)
    window.open_home().search.setText("qr")
    window.rebuild_views()
    assert window.open_home().search.text() == ""


def test_leaving_home_during_local_search_opens_nothing(open_window, services, loop):
    make_search(services)
    window = open_window(services)
    window.show()
    home = window.open_home()
    home.search.setText("manter o servidor sem dormir")
    home.submit()
    window.open_trash()
    drain(loop, services)
    assert "tool:ping" not in window.pages and home.panel.status.text() == ""
    window.open_home()
    home.search.setText("manter o servidor sem dormir ")  # só um espaço: nada muda
    drain(loop, services)


def test_many_large_snippets_stay_responsive(services):
    for number in range(150):
        add_snippet(services, f"Item {number}", " ".join(f"palavra{n}" for n in range(3000)))
    services.search.analyze("aquecimento")
    started = time.perf_counter()
    services.search.analyze("limpar palavra10 do servidor")
    assert time.perf_counter() - started < 1.0
