"""Uma frase comum acha cada ferramenta no Início, e abrir pelo resultado só preenche campos.

A busca aqui é a de quem acabou de instalar: só o texto dos manifestos, sem modelo e sem rede.
"""

import asyncio
import os
import socket
import subprocess
import sys
from contextlib import contextmanager

import pytest

from featherbox.core.params import validate_params
from featherbox.core.registry import ToolRegistry
from featherbox.core.search import content_terms, normalize
from featherbox.services.backup import AutoBackup, BackupManager
from featherbox.ui import main_window

MANIFESTS = ToolRegistry().manifests

# O que uma pessoa digitaria sem saber o nome da ferramenta. Ferramenta nova: ponha a sua aqui.
PHRASES = {
    "ampliar_imagem": "deixar uma foto pequena maior sem perder qualidade",
    "ata_reuniao": "anotar as decisões da reunião de hoje",
    "captura_tela": "esconder dados num screenshot com uma seta",
    "code_explainer": "entender um programa antigo linha a linha",
    "cofre_senhas": "guardar minhas senhas num lugar seguro",
    "color_palette": "descobrir as cores de uma foto",
    "conversor": "transformar mp4 em mp3",
    "conversor_dados": "passar json para yaml",
    "cortar_video": "tirar só um trecho de um vídeo",
    "cripto_arquivos": "proteger uma pasta com senha",
    "diff_compare": "ver a diferença entre dois textos",
    "espaco_disco": "meu computador está cheio, o que ocupa mais",
    "fake_data": "inventar uma massa de clientes para teste",
    "favicon_maker": "criar o ícone do meu site a partir da logo",
    "file_metadata": "ver em que lugar a foto foi tirada pelo gps",
    "image_batch": "tirar o fundo de várias fotos",
    "interview_simulator": "treinar para uma vaga de emprego",
    "leitor_jwt": "ver o que tem dentro de um token bearer",
    "limpa_metadados": "tirar a localização da foto",
    "link_suspeito": "saber se este e-mail é golpe",
    "ocr": "copiar o que está escrito num recibo escaneado",
    "painel_status": "ver se meus projetos estão no ar",
    "paleta_site": "quais fontes e cores este site usa",
    "pdf_split_merge": "juntar dois pdfs num só",
    "pdf_summary": "resumir um artigo longo",
    "ping": "não deixar meu servidor dormir",
    "pitch_outline": "montar os slides de uma apresentação",
    "project_diagram": "desenhar a arquitetura do meu projeto",
    "prompt_assistant": "escrever um pedido melhor para o chatgpt",
    "proofreader": "corrigir os erros de português do meu texto",
    "qr_batch": "código para a visita entrar no wifi",
    "qr_code": "criar um qr com o meu link",
    "queimar_legenda": "colocar legenda no vídeo",
    "reduzir_ruido": "tirar o chiado da gravação",
    "regex_sql_review": "por que minha query está lenta",
    "renomear_lote": "trocar o nome de muitos arquivos",
    "review_sentiment": "o que os clientes acham nos comentários",
    "senha_vazada": "saber se minha senha vazou",
    "snippets": "salvar um comando do terminal que uso sempre",
    "task_extractor": "tirar uma lista de afazeres de um e-mail",
    "tech_translator": "passar a documentação para o inglês",
    "tokens_custo": "quanto vou gastar com o gpt",
    "tone_checker": "minha mensagem ficou grossa ou agressiva",
    "transcricao": "passar uma gravação de voz para texto",
    "youtube": "baixar uma música do youtube",
}


def test_every_tool_has_a_phrase():
    assert PHRASES.keys() == MANIFESTS.keys(), "escreva em PHRASES a frase da ferramenta nova"


@pytest.mark.parametrize("tool_id", MANIFESTS)
def test_phrase_is_not_the_name_of_the_tool(tool_id):
    phrase, name = PHRASES[tool_id], MANIFESTS[tool_id].name
    assert normalize(name) not in normalize(phrase)
    assert not set(content_terms(name)) >= set(content_terms(phrase))


@pytest.mark.parametrize("tool_id", MANIFESTS)
def test_tool_is_among_the_first_three(services, tool_id):
    assert not services.search.semantic_ready
    found = services.search.analyze(PHRASES[tool_id])
    assert tool_id in found.tools[:3], found.tools
    assert not found.semantic


# -- abrir só preenche -----------------------------------------------------------
WATCHED = {
    "subprocess.Popen",
    "_winapi.CreateProcess",
    "os.startfile",
    "os.startfile/2",
    "os.system",
    "os.remove",
    "os.rename",
    "os.rmdir",
    "shutil.rmtree",
    "socket.connect",
    "socket.sendto",
    "socket.getaddrinfo",
}
_seen: list[str] | None = None  # só anota enquanto um teste pede
_installed = False


def _note(event: str, args: tuple) -> None:
    if _seen is None:
        return
    if event in WATCHED:
        _seen.append(f"{event} {args[:2]!r}")
    elif event == "open" and isinstance(args[0], str | bytes | os.PathLike):
        mode, flags = args[1], args[2] or 0
        writing = any(c in mode for c in "wax+") if mode else flags & (os.O_WRONLY | os.O_RDWR)
        # A primeira importação de um módulo pode gravar o .pyc.
        if writing and "__pycache__" not in os.fsdecode(args[0]):
            _seen.append(f"grava {os.fsdecode(args[0])}")


@contextmanager
def watching():
    """Arquivo gravado ou apagado, processo e rede, em qualquer thread deste processo.

    O gancho é do próprio Python: vale para qualquer biblioteca que passe por ele, mas não vê o
    banco (código nativo).
    """
    global _seen, _installed
    if not _installed:  # um gancho de auditoria não pode ser retirado
        sys.addaudithook(_note)
        _installed = True
    _seen = found = []
    try:
        yield found
    finally:
        _seen = None


def test_the_watch_sees_files_processes_and_network(tmp_path):
    with watching() as found:
        (tmp_path / "x.txt").write_text("x")
        (tmp_path / "x.txt").unlink()
        subprocess.run([sys.executable, "-c", ""], check=True)
        with socket.socket() as link, pytest.raises(OSError):
            link.connect(("127.0.0.1", 1))
    text = " ".join(found)
    assert all(word in text for word in ("grava", "os.remove", "subprocess.Popen", "connect"))


URL = "https://exemplo.com/pagina"


def _value(name: str, spec: dict):
    if spec.get("enum"):
        return spec["enum"][-1]
    if spec["type"] == "integer":
        return 3
    if spec["type"] == "boolean":
        return True
    return URL if name == "url" else "texto da prova"


def _params(tool_id: str) -> dict:
    manifest = MANIFESTS[tool_id]
    wanted = {name: _value(name, spec) for name, spec in manifest.params.items()}
    accepted, rejected = validate_params(manifest, wanted, f"abrir {URL}")
    assert not rejected
    return accepted


@pytest.fixture
def window(make_services, fake_deepseek, qtbot, loop):
    services = make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-falsa")
    services.settings.update(login_enabled=False)
    result = main_window.MainWindow(services, AutoBackup(BackupManager(services)))
    result.allow_close = True
    qtbot.addWidget(result)
    yield result
    result.shutdown()


@pytest.mark.parametrize("tool_id", MANIFESTS)
def test_opening_from_the_search_only_fills_fields(
    window, fake_deepseek, qtbot, loop, monkeypatch, tool_id
):
    errors = []  # a janela só registra a falha ao preencher, sem repassar
    monkeypatch.setattr(main_window.logger, "exception", lambda *args: errors.append(args))
    home = window.open_home()
    params = _params(tool_id)
    with watching() as found:
        home.search.setText(PHRASES[tool_id])
        assert tool_id in home.visible_ids()[:3]
        home.cards[home.visible_ids().index(tool_id)].click()
        page = window.pages[f"tool:{tool_id}"].widget()
        home.open_configured.emit(tool_id, params)  # o caminho da resposta da IA
        qtbot.wait(50)
        loop.run_until_complete(asyncio.sleep(0.05))
    assert window.pages[f"tool:{tool_id}"].widget() is page
    assert fake_deepseek.requests == []
    assert window.app.trash.count_pending() == 0 and not window.app._tasks
    assert found == [] and errors == []


def test_tools_that_declare_parameters_receive_them():
    """Sem ``apply_params`` a janela ignora os parâmetros em silêncio."""
    registry = ToolRegistry()
    for tool_id, manifest in MANIFESTS.items():
        if manifest.params:
            assert hasattr(registry.page_class(tool_id), "apply_params"), tool_id
