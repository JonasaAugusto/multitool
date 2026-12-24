"""Contrato de IA do kit e cliente DeepSeek, sem rede externa."""

from __future__ import annotations

import argparse
import ast
import asyncio
import io
import json
import logging
import socket
import sys
import time
import tomllib
from pathlib import Path

import httpx
import pytest
from loguru import logger as loguru_logger

import featherbox_kit.deepseek as kit_deepseek
from featherbox.core.log import setup_logging
from featherbox_kit import cli, cli_ai
from featherbox_kit.ai import (
    AIConnectionError,
    AIError,
    AIResponseError,
    AuthError,
    ChatResult,
    IncompleteError,
    MissingKeyError,
    RateLimitError,
    Usage,
    ask_json,
    is_complete,
    parse_json,
    require_complete,
    require_key,
    run_batch,
)
from featherbox_kit.deepseek import DeepSeekClient
from featherbox_kit.outgoing import protect, sending

ROOT = Path(__file__).resolve().parent.parent
KEY = "chave-secreta-de-teste"
MESSAGES = [{"role": "user", "content": "responda em json"}]


class FakeAI:
    """Só o método do protocolo: é tudo que outro fornecedor precisa ter."""

    def __init__(self, content, finish_reason="stop"):
        self.result = ChatResult(content, finish_reason=finish_reason, usage=Usage(1, 2, 3))
        self.options = {}

    async def chat(self, messages, **options):
        self.options = options
        return self.result


def reply(content="ok", **extra):
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}], **extra}


def client_for(body, status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        if isinstance(body, bytes):
            return httpx.Response(status, content=body)
        return httpx.Response(status, json=body)

    return DeepSeekClient(lambda: KEY, transport=httpx.MockTransport(handler))


def test_ask_json_accepts_any_client():
    fake = FakeAI('{"ok": true}')
    result = asyncio.run(ask_json(fake, MESSAGES, max_tokens=50))
    assert result.data == {"ok": True}
    assert result.usage == Usage(1, 2, 3)
    assert fake.options == {"json_mode": True, "max_tokens": 50}


@pytest.mark.parametrize(
    ("content", "finish"),
    [
        ("isto não é json", "stop"),
        ('{"ok": true}', "length"),
        ("", "stop"),
        ("{}", "stop"),
        ("[]", "stop"),
        ("null", "stop"),
        ("[" * 200_000, "stop"),
        (["lista"], "stop"),
    ],
)
def test_ask_json_rejects_bad_replies(content, finish):
    with pytest.raises(AIResponseError):
        asyncio.run(ask_json(FakeAI(content, finish), MESSAGES))


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        ("length", "^A resposta foi cortada antes de terminar.$"),
        ("max_tokens", "^A resposta foi cortada antes de terminar.$"),
        ("content_filter", "filtro de conteúdo"),
        ("insufficient_system_resource", "Faltou capacidade"),
        ("aborted", "abortou"),
    ],
)
def test_interrupted_reply_is_never_accepted(reason, message):
    """Mesmo com um JSON que se lê: o que falta pode ser o resto da lista."""
    result = ChatResult('{"itens": [1]}', finish_reason=reason, usage=Usage(1, 2, 3))
    assert not is_complete(result)
    for check in (require_complete, parse_json):
        with pytest.raises(IncompleteError, match=message) as caught:
            check(result)
        assert caught.value.usage == Usage(1, 2, 3)
    with pytest.raises(IncompleteError):
        asyncio.run(ask_json(FakeAI('{"itens": [1]}', reason), MESSAGES))
    body = {"choices": [{"message": {"content": "{}"}, "finish_reason": reason}]}
    with pytest.raises(IncompleteError):
        asyncio.run(client_for(body).chat_json(MESSAGES))


@pytest.mark.parametrize("reason", ["stop", "", "end_turn", None])
def test_other_reasons_are_complete(reason):
    result = ChatResult("{}", finish_reason=reason)
    assert is_complete(result)
    require_complete(result)


@pytest.mark.parametrize("content", ["não é json", "{}", None])
def test_refused_reply_tells_what_was_spent(content):
    with pytest.raises(AIResponseError) as caught:
        asyncio.run(ask_json(FakeAI(content), MESSAGES))
    assert caught.value.usage == Usage(1, 2, 3)
    assert AIResponseError("sem uso").usage == Usage()


def test_usage_can_be_added():
    assert sum([Usage(1, 2, 3), Usage(10, 20, 30)], Usage()) == Usage(11, 22, 33)
    with pytest.raises(TypeError):
        Usage() + 1


@pytest.mark.parametrize("value", [0, False])
def test_ask_json_keeps_falsy_values_that_are_not_empty(value):
    assert asyncio.run(ask_json(FakeAI(json.dumps(value)), MESSAGES)).data == value


# -- lotes ---------------------------------------------------------------------
def batch_of(third, calls):
    """Cinco pedidos; o terceiro devolve ou levanta ``third``."""

    async def ask_one(index):
        calls.append(index)
        if index == 2 and isinstance(third, BaseException):
            raise third
        result = await ask_json(FakeAI(third if index == 2 else f'"r{index}"'), MESSAGES)
        return result.data, result.usage

    return [lambda index=index: ask_one(index) for index in range(5)]


def test_batch_goes_on_after_a_bad_reply():
    calls, received = [], []
    jobs = batch_of("{cortado", calls)
    run = asyncio.run(run_batch(jobs, on_result=lambda *item: received.append(item)))
    assert run.results == ["r0", "r1", "r3", "r4"]
    assert run.errors == {2: "A IA não devolveu um JSON válido."}
    assert run.usage == Usage(5, 10, 15)  # a recusada também foi cobrada
    assert not run.stopped and calls == [0, 1, 2, 3, 4]
    assert received[2] == (3, "r3", Usage(1, 2, 3))


@pytest.mark.parametrize(
    "error", [AIError("Saldo insuficiente."), MissingKeyError("Sem chave."), RateLimitError("429")]
)
def test_batch_stops_when_the_next_would_fail_too(error):
    calls = []
    run = asyncio.run(run_batch(batch_of(error, calls)))
    assert run.stopped and run.errors == {2: str(error)}
    assert run.results == ["r0", "r1"] and run.usage == Usage(2, 4, 6)
    assert calls == [0, 1, 2]


def test_resumed_batch_does_not_pay_twice():
    calls, received = [], {}

    def keep(index, value, _usage):
        received[index] = value

    asyncio.run(run_batch(batch_of(AIConnectionError("caiu"), calls), on_result=keep))
    calls.clear()
    run = asyncio.run(run_batch(batch_of('"r2"', calls), on_result=keep, skip=received))
    assert calls == [2, 3, 4] and run.usage == Usage(3, 6, 9)
    assert received == {index: f"r{index}" for index in range(5)}


def test_cancelled_batch_already_delivered_what_came():
    received, calls = [], []

    async def scenario():
        waiting = asyncio.Event()

        async def hang():
            waiting.set()
            await asyncio.Event().wait()

        jobs = batch_of("0", calls)
        jobs[2] = hang
        task = asyncio.create_task(
            run_batch(jobs, on_result=lambda index, value, _: received.append((index, value)))
        )
        await waiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert received == [(0, "r0"), (1, "r1")] and calls == [0, 1]


@pytest.mark.parametrize("content", [["a"], 7, {"a": 1}, None, "", "  "])
def test_deepseek_rejects_content_that_is_not_text(content):
    with pytest.raises(AIResponseError):
        asyncio.run(client_for(reply(content)).chat(MESSAGES))


@pytest.mark.parametrize(
    "body",
    [["lista"], "texto", 3, {}, {"choices": []}, {"choices": {}}, {"choices": ["x"]}, b"<html>"],
)
def test_deepseek_rejects_unexpected_body(body):
    with pytest.raises(AIResponseError):
        asyncio.run(client_for(body).chat(MESSAGES))


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            Usage(10, 5, 15),
        ),
        (None, Usage()),
        ("muito", Usage()),
        ({"prompt_tokens": "10", "completion_tokens": -1, "total_tokens": True}, Usage()),
    ],
)
def test_deepseek_usage(usage, expected):
    result = asyncio.run(client_for(reply(usage=usage)).chat(MESSAGES))
    assert result.usage == expected


def test_deepseek_request_body():
    seen = []
    client = client_for(reply(), seen=seen)
    asyncio.run(client.chat(MESSAGES, max_tokens=321))
    asyncio.run(client.chat(MESSAGES, model="deepseek-v4-pro", reasoning_effort="high"))
    assert seen[0]["max_tokens"] == 321
    assert seen[0]["model"] == "deepseek-flash"
    assert seen[0]["reasoning_effort"] == "low"
    assert "max_tokens" not in seen[1]
    assert seen[1]["model"] == "deepseek-v4-pro"
    assert seen[1]["reasoning_effort"] == "high"


def test_chat_json_keeps_old_contract():
    assert asyncio.run(client_for(reply("{}")).chat_json(MESSAGES)) == {}
    with pytest.raises(AIResponseError, match="DeepSeek não devolveu um JSON"):
        asyncio.run(client_for(reply("oi")).chat_json(MESSAGES))


def test_cancel_interrupts_call():
    async def scenario(url):
        task = asyncio.create_task(DeepSeekClient(lambda: KEY, base_url=url).chat(MESSAGES))
        await asyncio.sleep(0.5)
        assert not task.done()
        start = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.monotonic() - start

    with socket.create_server(("127.0.0.1", 0)) as silent:  # aceita e nunca responde
        elapsed = asyncio.run(scenario(f"http://127.0.0.1:{silent.getsockname()[1]}"))
    assert elapsed < 2


@pytest.mark.parametrize(
    ("status", "kind"), [(401, AuthError), (429, RateLimitError), (500, AIError)]
)
def test_errors_and_log_hide_key_and_body(status, kind, caplog):
    body = {"error": f"corpo-sigiloso {KEY}"}
    with caplog.at_level(logging.DEBUG), pytest.raises(kind) as caught:
        asyncio.run(client_for(body, status).chat(MESSAGES))
    text = str(caught.value) + caplog.text
    assert f"HTTP {status}" in caplog.text
    assert KEY not in text
    assert "corpo-sigiloso" not in text


@pytest.mark.parametrize("key", ["chave-ção-secreta", "chave\nsecreta"])
def test_malformed_key_is_refused_without_leaking(key):
    client = DeepSeekClient(lambda: key, base_url="http://127.0.0.1:9")
    with pytest.raises(AuthError) as caught:
        asyncio.run(client.chat(MESSAGES))
    assert key not in str(caught.value)
    assert caught.value.__cause__ is None


def test_connection_error():
    def refuse(request):
        raise httpx.ConnectError("recusada", request=request)

    client = DeepSeekClient(lambda: KEY, transport=httpx.MockTransport(refuse))
    with pytest.raises(AIConnectionError):
        asyncio.run(client.chat(MESSAGES))


def test_old_module_is_the_kit_module():
    import featherbox.services.deepseek as old
    from featherbox.services import deepseek as from_package

    assert old is kit_deepseek
    assert from_package is kit_deepseek
    assert old.DeepSeekError is AIError


def test_context_gives_the_client_and_the_model_of_the_manifest(services):
    context = services.tool_context("proofreader")
    assert context.ai is services.deepseek
    assert context.ai_model == kit_deepseek.DeepSeekModel.FLASH
    assert services.tool_context("code_explainer").ai_model == kit_deepseek.DeepSeekModel.PRO


def test_kit_log_reaches_app_once_and_redacted():
    lines = []
    kit_logger = logging.getLogger("featherbox_kit.teste")
    try:
        setup_logging(None, console=False)
        setup_logging(None, console=False)
        loguru_logger.add(lines.append, format="{message}")
        kit_logger.warning("falhou com %s", "Bearer abcdefghijklmnop")
        try:
            raise RuntimeError("sk-segredo-na-excecao")
        except RuntimeError:
            kit_logger.exception("quebrou")
    finally:
        loguru_logger.remove()
    assert len(lines) == 2
    assert "Bearer ***" in lines[0]
    assert "RuntimeError" in lines[1]
    assert "segredo" not in "".join(lines)


def _kit_imports() -> set[str]:
    """Pacotes de terceiros importados em qualquer ponto do kit, inclusive dentro de funções."""
    names = set()
    for path in (ROOT / "featherbox_kit").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names.add(node.module.split(".")[0])
    return names - sys.stdlib_module_names - {"featherbox_kit"}


def test_dependency_table_matches_project():
    """A exportação só acerta se a tabela tiver tudo que o kit importa, nas versões do projeto."""
    table = tomllib.loads(
        (ROOT / "featherbox_kit" / "dependencias.toml").read_text(encoding="utf-8")
    )["importacoes"]
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    pinned = set(project["dependencies"]).union(*project["optional-dependencies"].values())
    assert set(table) == _kit_imports()
    assert set(table.values()) <= pinned


# -- chave e opções da linha de comando ----------------------------------------
def test_require_key():
    with pytest.raises(MissingKeyError, match="^Configure a chave.$"):
        require_key(DeepSeekClient(lambda: ""), "Configure a chave.")
    require_key(DeepSeekClient(lambda: KEY), "x")
    require_key(FakeAI("{}"), "x")  # outro fornecedor não precisa ter has_key


def test_missing_key_message_comes_from_the_client():
    """Fora do app não há Configurações: quem cria o cliente diz onde a chave é informada."""
    for options, expected in (
        ({}, "variável de ambiente DEEPSEEK_API_KEY"),
        ({"missing_key": "Fale com o suporte."}, "^Fale com o suporte.$"),
    ):
        client = DeepSeekClient(lambda: "", **options)
        with pytest.raises(MissingKeyError, match=expected):
            require_key(client)
        with pytest.raises(MissingKeyError, match=expected):
            asyncio.run(client.chat(MESSAGES))


@pytest.fixture
def no_key(monkeypatch):
    monkeypatch.delenv(cli_ai.KEY_VARIABLE, raising=False)
    monkeypatch.delenv(cli_ai.URL_VARIABLE, raising=False)


@pytest.fixture
def sent(monkeypatch):
    """Endereço e chave de cada envio; nenhum chega à rede."""
    calls = []

    async def refuse(self, *_args, **_options):
        calls.append((self.base_url, self._api_key()))
        raise AuthError("Chave da DeepSeek inválida.")

    monkeypatch.setattr(DeepSeekClient, "chat", refuse)
    return calls


def ask(client=None):
    return cli.run(lambda: asyncio.run(cli_ai.client_or_env(client).chat(MESSAGES)), AIError)


@pytest.mark.parametrize("value", [None, "", "  "])
def test_without_key_nothing_is_sent(no_key, sent, monkeypatch, capsys, value):
    if value is not None:
        monkeypatch.setenv(cli_ai.KEY_VARIABLE, value)
    assert ask() == 1
    assert capsys.readouterr() == ("", "Erro: defina a variável de ambiente DEEPSEEK_API_KEY.\n")
    assert not sent


def test_client_of_the_environment_never_shows_the_key(no_key, sent, monkeypatch, capsys):
    monkeypatch.setenv(cli_ai.KEY_VARIABLE, f" {KEY}\n")
    assert ask() == 1
    monkeypatch.setenv(cli_ai.URL_VARIABLE, "http://127.0.0.1:9/")
    assert ask() == 1
    monkeypatch.setenv(cli_ai.URL_VARIABLE, "http://exemplo.com")
    assert ask() == 1
    parser = argparse.ArgumentParser()
    cli_ai.add_ai(parser)
    parser.print_help()
    assert sent == [("https://api.deepseek.com", KEY), ("http://127.0.0.1:9", KEY)]
    out, err = capsys.readouterr()
    assert "inválida" in err and "HTTPS" in err and KEY not in out + err


def test_received_client_is_used_without_looking_for_the_key(no_key):
    fake = FakeAI("{}")
    assert cli_ai.client_or_env(fake) is fake


def test_ai_options_and_notice():
    parser = argparse.ArgumentParser(epilog="Exemplo.")
    cli_ai.add_ai(parser, "o texto e o objetivo")
    args = parser.parse_args(["--modelo", "outro", "--uso"])
    assert (args.modelo, args.uso) == ("outro", True)
    text = " ".join(parser.format_help().split())
    assert "Exemplo. Privacidade: o texto e o objetivo são enviados à DeepSeek" in text
    assert cli_ai.KEY_VARIABLE in text


def test_usage_goes_to_stderr(capsys):
    cli_ai.show_usage(Usage(10, 5, 15))
    assert capsys.readouterr() == ("", "Tokens: entrada 10, saída 5, total 15\n")


def test_usage_with_model_adds_the_ceiling_and_the_date(capsys):
    line = "Tokens: entrada 1000, saída 0, total 1000\n"
    cli_ai.show_usage(Usage(1000, 0, 1000), "deepseek-flash")
    cost = "Custo: até US$ 0,0003 (preço de pico da DeepSeek em 24/12/2026)\n"
    assert capsys.readouterr() == ("", line + cost)
    cli_ai.show_usage(Usage(1000, 0, 1000), "outro")
    assert capsys.readouterr() == ("", line)


def test_preview_options():
    parser = argparse.ArgumentParser()
    cli_ai.add_preview(parser)
    args = parser.parse_args([])
    assert (args.ver_envio, args.sem_mascara) == (False, False)
    args = parser.parse_args(["--ver-envio", "--sem-mascara"])
    assert (args.ver_envio, args.sem_mascara) == (True, True)
    assert "continuam mascarados" in " ".join(parser.format_help().split())


def test_preview_sends_nothing_and_needs_no_key(no_key, sent, capfdbinary):
    text = protect("Olá 🎉\r\nana@exemplo.com\n")
    messages = [{"role": "system", "content": "Regras."}, {"role": "user", "content": text.text}]
    cli_ai.show_sending(sending([messages], [text]))
    out, err = capfdbinary.readouterr()
    assert out == text.text.encode()  # nem a quebra de linha muda
    shown = err.decode(sys.stderr.encoding or "utf-8", "replace")
    assert "nada foi enviado" in shown and "EMAIL 1" in shown and "Regras." in shown
    assert "cerca de" in shown and "ana@" not in shown
    assert not sent


def _to_send():
    text = protect("Olá\u202e 🎉\tana@exemplo.com\x1b[2J")
    messages = [{"role": "system", "content": "Regras."}, {"role": "user", "content": text.text}]
    return sending([messages, messages], [text])


@pytest.mark.parametrize(
    "typed,accepted",
    [("s\n", True), (" SIM \n", True)]
    + [(typed, False) for typed in ("n\n", "\n", "", "sim senhor\n", "y\n")],
)
def test_sending_waits_for_a_yes(monkeypatch, capsys, typed, accepted):
    monkeypatch.setattr(cli_ai, "someone_is_there", lambda: True)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed))
    if accepted:
        cli_ai.confirm_sending(_to_send(), note="Custo máximo: um\x1b[2J.")
    else:
        with pytest.raises(cli_ai.SendingRefused, match="nada foi enviado"):
            cli_ai.confirm_sending(_to_send())
    out, err = capsys.readouterr()
    assert out == "" and err.endswith("[s/N] ")
    assert ("Custo máximo: um\\u001b[2J.\nEnviar à DeepSeek?" in err) == accepted
    assert "Regras." in err and "Pedido 2 de 2" in err and "EMAIL 1" in err and "2 pedidos" in err
    # O que mexeria no terminal aparece como código.
    assert "\\u202e" in err and "\\u001b[2J" in err and "\x1b" not in err and "\u202e" not in err


class _Stream(io.StringIO):
    def __init__(self, person):
        super().__init__("s\n")
        self.person = person

    def isatty(self):
        return self.person


@pytest.mark.parametrize("stdin,stderr", [(True, False), (False, True), (False, False)])
def test_without_a_person_only_the_explicit_option_sends(monkeypatch, stdin, stderr):
    """Um "s" vindo de um arquivo não vale, nem o de quem não está vendo a prévia."""
    monkeypatch.setattr(sys, "stdin", _Stream(stdin))
    monkeypatch.setattr(sys, "stderr", shown := _Stream(stderr))
    with pytest.raises(AIError, match="--sim"):
        cli_ai.confirm_sending(_to_send())
    cli_ai.confirm_sending(_to_send(), yes=True)
    assert shown.getvalue() == "s\n"
    monkeypatch.setattr(sys, "stdin", None)  # programa sem terminal
    assert not cli_ai.someone_is_there()


def test_the_option_starts_off():
    parser = argparse.ArgumentParser()
    cli_ai.add_confirmation(parser)
    assert not parser.parse_args([]).sim and parser.parse_args(["--sim"]).sim
