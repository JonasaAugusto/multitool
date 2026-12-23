# Como criar uma ferramenta

Este é o **contrato**. Uma ferramenta é uma pasta em `featherbox/tools/<id>/`. Ela aparece no
Início, na barra lateral, na busca e no build sem editar nenhum arquivo fora da pasta, e pode ser
levada para outro projeto com um comando. Modelos prontos:

- `qr_code`: caso simples, gera um arquivo;
- `proofreader`: usa IA recebida por parâmetro;
- `transcricao`: modelo local, download e processo separado.

`scripts/ferramentas_pendentes.txt` lista as ferramentas antigas, ainda fora deste formato. Não use
o código delas como modelo. Ferramenta nova nunca entra nessa lista.

## Regras para trabalho em paralelo

- Altere **somente** `featherbox/tools/<id>/`. Mudança em `featherbox_kit/` ou no núcleo é feita por
  quem integra: descreva a necessidade no seu relatório em vez de editar.
- Não edite `pyproject.toml`, `requirements*.txt` da raiz nem o `.spec`. Quem integra atualiza os
  extras e os locks.
- Não importe outra ferramenta. Código comum vai para o kit.
- Ferramenta convertida **não importa `featherbox`**, nem na tela. Só `tests/test_ui.py` pode.
- Sem segredos, caminhos locais, e-mail ou dados reais em código, testes e documentação.

## Estrutura

```text
featherbox/tools/minha_tool/
    __init__.py            # só docstring
    tool.toml              # manifesto
    logic.py               # lógica pura, sem Qt e sem featherbox
    cli.py                 # linha de comando
    requirements.txt       # dependências da lógica, com ==; se não houver, só um comentário
    README.md              # inclui a seção "Usar em outro projeto"
    tests/__init__.py
    tests/test_logic.py
    tests/test_cli.py
    ui.py                  # opcional: a tela
    tests/test_ui.py       # se houver tela; usa o app e não é exportado
    LICENCAS.md            # se houver código derivado ou modelo de terceiros
    icon.svg               # opcional (usa stroke="currentColor"); ou um ícone embutido
```

Do `__init__.py` até `tests/test_cli.py`, tudo é obrigatório. O `id` é o nome da pasta: minúsculas,
dígitos e `_`, diferente de qualquer módulo da biblioteca padrão do Python. O app exige a tela para
abrir a ferramenta; quem a leva para outro projeto pode apagá-la.

Outros módulos são permitidos e seguem as regras da lógica, a menos que só a tela os importe.

## `tool.toml`

```toml
id = "minha_tool"
name = "Minha ferramenta"
description = "Uma frase que aparece no card e no topo da tela."
category = "Dev"                    # Mídia | Dev | Produtividade | Segurança
entry = "ui:MinhaPagina"
icon = "code"                       # ou "icon.svg"
order = 100                         # menor aparece antes
keywords = ["termos", "de", "busca"]
output_types = ["arquivo:pdf"]      # arquivo:<ext> | texto | json | tarefas | imagem
ai_model = "flash"                  # só se usar DeepSeek: "flash" ou "pro"
service = "service:MeuServico"      # opcional
tray_toggle = "Meu serviço"         # opcional: liga/desliga na bandeja (exige service)

[params]                            # o que a busca inteligente poderá pré-configurar
formato = { type = "string", enum = ["a", "b"], description = "..." }
```

Na busca inteligente, a DeepSeek só preenche o que está em `[params]`, e o núcleo valida antes de
chamar `apply_params`: `type` é obrigatório (`string`, `integer`, `number` ou `boolean`); `enum`,
`minimum` e `maximum` são respeitados quando declarados; um parâmetro chamado `url` (ou com
`format = "url"`) só passa se o endereço estiver na frase do usuário. `apply_params` apenas
preenche campos: nunca execute, envie ou baixe nada a partir dele.

Campos desconhecidos são rejeitados. Uma ferramenta com manifesto inválido é ignorada (com erro
no log) sem derrubar o app. Ícones embutidos: `home trash settings menu tool qrcode activity save
eye restore search logout folder file image audio video text code shield sparkles cloud refresh
play stop`.

## Lógica (`logic.py`)

- Recebe dados e devolve resultado. Não conhece tela, banco, Lixeira nem configurações.
- Não importa `featherbox`, PySide6 nem `featherbox_kit.qt`, nem por meio de outro módulo.
- Imports entre arquivos da ferramenta são relativos: `from . import logic`.
- Pasta de trabalho, chave, cliente de IA e armazenamento chegam por parâmetro.
- Erro esperado vira uma exceção própria, com mensagem em português pronta para mostrar.
- Biblioteca pesada é importada dentro da função que a usa.
- Import dinâmico só com o nome escrito por extenso: é a leitura dos imports que decide o que vai
  na exportação.

```python
"""Conta palavras, sem Qt."""

from __future__ import annotations


class InputError(ValueError):
    pass


def count(text: str) -> int:
    if not text.strip():
        raise InputError("Digite um texto.")
    return len(text.split())
```

## Linha de comando (`cli.py`)

Roda com `python -m minha_tool.cli` na pasta exportada e com
`python -m featherbox.tools.minha_tool.cli` no repositório.

- `main(argv=None) -> int`, com `argparse` e `--help`.
- O resultado sai na saída padrão, ou no arquivo de `--saida`; avisos, andamento e erros, no stderr.
- Códigos de saída: 0 certo, 1 falha, 2 uso errado (o do `argparse`), 130 se for útil distinguir a
  interrupção.
- Arquivo existente só é trocado com `--substituir`.
- Ajuste a codificação da saída, como abaixo: redirecionada no Windows, ela pode não ser UTF-8.
- Chave de API só por variável de ambiente, nunca por argumento. A ajuda avisa o que sai do
  computador.

```python
"""Contador pela linha de comando: ``python -m minha_tool.cli "um texto"``."""

from __future__ import annotations

import argparse
import sys

from . import logic


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Conta as palavras de um texto.")
    parser.add_argument("texto")
    args = parser.parse_args(argv)
    try:
        print(logic.count(args.texto))
    except logic.InputError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Para ler da entrada padrão e gravar em arquivo, siga `qr_code/cli.py`.

## Tela (`ui.py`)

```python
"""Tela do contador."""

from __future__ import annotations

from PySide6.QtWidgets import QPlainTextEdit

from featherbox_kit.qt.widgets import Card, SaveButton, StatusLabel, ToolPage, button, row

from . import logic


class MinhaPagina(ToolPage):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, parent)  # já cria título e descrição
        card = Card("Entrada")
        self.text = QPlainTextEdit()
        run = button("Contar", "primary")
        run.clicked.connect(self.generate)
        card.body.addWidget(self.text)
        card.body.addLayout(row(run))
        self.save = SaveButton(ctx)  # obrigatório se gerar arquivo
        self.status = StatusLabel()
        for widget in (card, self.save, self.status):
            self.body.addWidget(widget)
        self.body.addStretch(1)

    def generate(self) -> None:
        try:
            total = logic.count(self.text.toPlainText())
        except logic.InputError as error:
            self.status.show_message(str(error), "error")
            return
        self.save.set_artifact(self.ctx.files.create("contagem.txt", str(total).encode()))
        self.status.show_message(f"{total} palavra(s).")

    def apply_params(self, params) -> None:  # opcional (busca inteligente)
        self.text.setPlainText(params.get("texto", ""))


if __name__ == "__main__":  # python -m minha_tool.ui, na pasta exportada
    from featherbox_kit.qt.host import StandaloneContext, run_page

    raise SystemExit(run_page(MinhaPagina, StandaloneContext("minha_tool"), title="Contador"))
```

A tela é criada na primeira abertura, mantida em cache e já fica dentro de uma área rolável. Não
aplique cores fixas: o tema cuida disso. Se houver trabalho em andamento, `shutdown()` o cancela.

`featherbox_kit.qt.widgets` traz `ToolPage`, `Card`, `button(texto, "primary"|"danger", icone)`,
`heading`, `subtitle`, `muted`, `row`, `StatusLabel`, `EmptyState`, `FileDropArea(extensions=[...],
multiple=True)` (sinal `files_selected`), `SaveButton`, `save_artifact`, `restyle` e os módulos
`dialogs`, `icons` e `theme` (`theme.current()` dá as cores do tema). Para o resto, use widgets
padrão do Qt.

### O contexto (`ctx`)

Dentro do app a tela recebe o contexto do Featherbox; fora dele, um
`featherbox_kit.qt.host.StandaloneContext`. Use só o que existe nos dois:

| Membro | Uso |
|---|---|
| `ctx.files.create(nome, bytes)` | grava em área temporária e devolve o item (`id`, `name`, `path`, `is_pending`) |
| `ctx.files.get(id)`, `.save_to(id, destino)`, `.discard(id)` | itens criados pela ferramenta |
| `ctx.run_async(corrotina, on_done, on_error)` | executa no laço da interface e devolve a tarefa |
| `ctx.ai`, `ctx.ai_model` | cliente de IA e nome do modelo, para repassar à lógica |
| `ctx.models_dir` | modelos baixados sob demanda |
| `ctx.set_signal(nivel, texto)`, `ctx.clear_signal()` | `ok`, `warn`, `error` ou `busy` |
| `ctx.notify(titulo, mensagem)` | aviso na bandeja ou na janela avulsa |

O contexto do app tem mais: `ctx.data` (registros cifrados), `ctx.settings`,
`ctx.confirm_change()`, `ctx.service()`, `ctx.files.writing()`, `.adopt()`, `.temp_dir()` e
`.pending()`. **Nada disso existe fora do app.** Para um intermediário, use `tempfile`. Uma
ferramenta que precise de dados salvos recebe o armazenamento por parâmetro na lógica, e a tela tem
de abrir sem ele.

`StandaloneContext` aceita `ai=`, `ai_model=` e `models_dir=`. Se a ferramenta baixa modelos, defina
`default_models_dir()` em `logic.py`, sem argumentos obrigatórios: o README exportado passa a
usá-la, e tela e linha de comando acham o mesmo modelo.

**Regra de ouro:** nada gerado é persistente. A saída da tela vai para a área temporária (no app,
aparece na Lixeira) e só vira arquivo do usuário pelo botão Salvar. Na linha de comando, quem grava
é o usuário, com `--saida`.

## O kit

`featherbox_kit` acompanha a ferramenta exportada, só com os módulos que ela usa.

| Módulo | Quando usar |
|---|---|
| `ai` | contrato de IA: `AIClient`, `ChatResult`, `Usage`, `ask_json`, `AIError` e derivadas |
| `deepseek` | `DeepSeekClient`, o cliente pronto; só no `cli.py` e nos testes |
| `programs` | `find_program` e `run_program`: ffmpeg e outros executáveis, com andamento e cancelamento |
| `download` | `fetch`: modelos com revisão fixa, retomada, espaço em disco e SHA-256 |
| `files` | `FileError`, o erro dos arquivos do contexto |
| `transcription` | motor Whisper em processo separado (`runner`, `model`, `audio`, `system`, `cuda`) |
| `qt.widgets`, `qt.dialogs`, `qt.icons`, `qt.theme` | peças de tela; só em `ui.py` |
| `qt.host` | `StandaloneContext` e `run_page`: a tela fora do app |

`featherbox.ui.api` ainda existe para as ferramentas pendentes; numa convertida, o portão recusa.

## Memória e travamentos

- Nunca bloqueie a interface. Trabalho de CPU ou disco vai para uma thread:

```text
self.ctx.run_async(asyncio.to_thread(logic.converter, origem, destino), self.done, self.failed)
```

  Não toque em widgets dentro da thread; use os callbacks.
- Modelo muito pesado roda em processo separado, para a memória voltar ao sistema. Exemplo:
  `featherbox_kit/transcription/runner.py`. O programa que chama precisa da guarda
  `if __name__ == "__main__":`.
- Executável externo: `run_program`, com lista de argumentos. Comando montado pelo usuário só roda
  por clique, depois de mostrado.

## IA

A lógica recebe o cliente e não sabe qual é o fornecedor:

```text
from featherbox_kit.ai import AIClient, ask_json


async def resumir(client: AIClient, model: str | None, texto: str) -> str:
    reply = await ask_json(client, mensagens(texto), model=model)  # as mensagens pedem JSON
    return validar(reply.data)  # reply.usage traz os tokens
```

- Na tela: `logic.resumir(self.ctx.ai, self.ctx.ai_model, texto)`, por `ctx.run_async`. Para
  cancelar, cancele a tarefa devolvida.
- Na linha de comando: `main(argv=None, client=None)`; sem `client`, cria o `DeepSeekClient` com a
  chave de `DEEPSEEK_API_KEY`. Exemplo: `proofreader/cli.py`.
- No teste e em outro projeto, qualquer objeto com `chat` serve:

```python
import asyncio

from featherbox_kit.ai import ChatResult, Usage, ask_json


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. Em falha, levante AIError.
        return ChatResult('{"resumo": "curto"}', usage=Usage(10, 5, 15))


reply = asyncio.run(ask_json(MinhaIA(), [{"role": "user", "content": "Responda em JSON."}]))
assert reply.data == {"resumo": "curto"}
```

Envie dados **somente** por ação explícita do usuário e deixe claro na tela que o conteúdo vai para
a DeepSeek. Não registre prompts nem respostas em log. O texto do usuário é dado, não instrução:
delimite-o, como em `proofreader/logic.py`. Valide a resposta; não a execute nem renderize HTML.

## Rede (HTTPS)

Use `httpx` com a verificação padrão: o núcleo faz o processo validar certificados pelo
repositório do Windows (`core/net.py`), o que cobre antivírus e proxies que inspecionam HTTPS.
**Nunca** desligue a verificação (`verify=False` e afins); um teste procura isso no código.

## Serviço em segundo plano

Só no app: `service.py` com uma subclasse de `featherbox.core.tool.ToolService` (`is_active`,
`set_active`, `on_settings_changed`, `shutdown`). Roda no laço asyncio da interface, começa
desligado, sinaliza com `ctx.set_signal` enquanto ativo e para tudo em `shutdown`. Exemplo:
`ping/service.py`.

O formato exportável ainda não cobre serviços: esse import é recusado pelo portão. O caminho será
definido ao converter `ping` e `snippets`. Se a sua ferramenta precisa de um, fale com quem integra
antes de começar.

## Dependências e licenças

`requirements.txt` lista o que a lógica e a linha de comando importam, uma por linha, com `==`. O
PySide6 não entra: a exportação o põe em `requirements-tela.txt`. O que o kit importa vem de
`featherbox_kit/dependencias.toml`; se você também declarar, a versão tem de ser a mesma.

Confira a **licença**: o projeto é MIT; não adicione GPL/AGPL (ex.: PySide6-Fluent-Widgets, PyMuPDF).
LGPL e executáveis externos (ex.: ffmpeg) precisam ser citados no seu relatório. Prefira poucas
dependências e versões publicadas há algumas semanas. As licenças dos pacotes são reunidas na
exportação; em `LICENCAS.md` ponha só o que ela não descobre: código derivado e pesos de modelo, com
origem, versão e licença.

Quem integra roda `scripts/lock.ps1`, `scripts/setup.ps1` e `scripts/gerar_avisos.py`. Se a
dependência já está nos locks, basta `python scripts/sync_extras.py`. Biblioteca pesada entra em
`HEAVY_MODULES` (`featherbox/selftest.py`). Para instalar na sua máquina:
`uv pip install --python .venv\Scripts\python.exe -r featherbox\tools\<id>\requirements.txt`.

## README da ferramenta

Diga o que faz, entrada, saída, dependências, privacidade e limites. A seção **Usar em outro
projeto** é obrigatória, com esse título exato em nível 2, e vai para o README exportado. O primeiro
bloco `python` dela é executado pelo portão, só com `requirements.txt` instalado e sem rede:

````markdown
## Usar em outro projeto

```python
from minha_tool import logic

assert logic.count("bom dia") == 2
```
````

Os imports são absolutos, a partir do `id`, e nada de `featherbox`. Comandos e exemplos que precisam
de rede, chave ou modelo vão em blocos `text`.

## Testes

| Arquivo | O que testa | Vai na exportação |
|---|---|---|
| `tests/test_logic.py` | lógica, com `from .. import logic` | sim |
| `tests/test_cli.py` | `main([...])`: resultado, códigos de saída, arquivo existente | sim |
| `tests/test_ui.py` | tela dentro do app | não |

Os dois primeiros não usam Qt nem as fixtures do app. O terceiro usa as do `conftest.py` da raiz:
`services`, `tool_context("id")` (dados temporários), `qtbot` e `fake_deepseek` (servidor local; passe
`make_services(deepseek_base_url=fake_deepseek.url, deepseek_api_key="chave-de-teste")`). Diálogos:
`monkeypatch.setattr(dialogs, "ask_save_path", ...)`, com `from featherbox.ui import dialogs`. Nenhum
teste usa rede ou chave real.

## Exportar e conferir

```powershell
.venv\Scripts\python.exe -m featherbox exportar minha_tool C:\destino\pasta-nova
.venv\Scripts\python.exe scripts\portao_exportacao.py minha_tool --tela
.venv\Scripts\python.exe scripts\portao_exportacao.py
```

**Exportar** copia a ferramenta, as partes usadas do kit, os requisitos e as licenças para uma pasta
nova ou vazia. Se algo estiver fora do formato, lista arquivo e linha e não copia nada. Arquivos
ocultos, dados e nomes que parecem segredo ficam de fora e são informados.

O **portão** exporta para uma pasta temporária, cria um ambiente novo, instala só o que foi
exportado e roda os testes, a ajuda da linha de comando e o exemplo do README. Com `--tela`, instala
o PySide6 e abre a página sem mostrar janela. Sem ids, verifica todas as convertidas. Ele baixa
pacotes, então precisa de internet ou do cache do uv. A parte rápida, sem rede, roda nos testes:
`tests/test_modularidade.py`.

## Definição de pronto

```powershell
.venv\Scripts\python.exe -m pytest featherbox/tools/minha_tool tests/test_modularidade.py
.venv\Scripts\python.exe -m ruff check featherbox/tools/minha_tool
.venv\Scripts\python.exe scripts\portao_exportacao.py minha_tool --tela
```

- [ ] caminho feliz e ao menos um erro ou borda, na lógica e na linha de comando;
- [ ] portão aprovado com `--tela`;
- [ ] teste manual no app, com `.venv\Scripts\python.exe -m featherbox` e `FEATHERBOX_DATA_DIR`
      apontando para uma pasta temporária;
- [ ] nenhuma biblioteca pesada importada antes de abrir a ferramenta;
- [ ] README escrito e licenças conferidas.

## Converter uma ferramenta antiga

A conversão não muda resultado, manifesto nem dados salvos. O exemplo é o `qr_code`; veja a mudança
real com `git show fbf7681`.

1. Rode `scripts\portao_exportacao.py qr_code`: ele aceita ferramenta pendente e lista o que falta,
   com arquivo e linha.
2. **Lógica:** troque `from featherbox.tools.qr_code import logic` por `from . import logic` e tire
   do `logic.py` tudo que venha de `featherbox`. A do `qr_code` já era pura. Com IA, a função passa a
   receber `client: AIClient` e `model`.
3. **Tela:** troque `featherbox.ui.api` por `featherbox_kit.qt.widgets`, e `ctx.deepseek` e
   `ctx.deepseek_model` por `ctx.ai` e `ctx.ai_model`. Acrescente o bloco `__main__` com `run_page`.
4. **Linha de comando:** crie o `cli.py`.
5. **Testes:** separe o arquivo antigo em `test_logic.py` e `test_ui.py`, sem mudar o que cada caso
   confere; crie `test_cli.py` e `tests/__init__.py`.
6. **Requisitos e README:** crie `requirements.txt`, mesmo que só com um comentário, e a seção "Usar
   em outro projeto".
7. Rode a definição de pronto.
8. Retire o id de `scripts/ferramentas_pendentes.txt`. A partir daí o portão e
   `tests/test_modularidade.py` cobram o formato. Em trabalho paralelo, quem integra faz este passo e
   roda `scripts/sync_extras.py` se os requisitos mudaram.
