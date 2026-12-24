# Como criar uma ferramenta

Este é o **contrato**. Uma ferramenta nova é uma pasta em `featherbox/tools/<id>/`; ela aparece na
Home, na sidebar, na busca e no build sem editar nenhum arquivo fora da pasta. Exemplos reais:
`featherbox/tools/qr_code/` (gera arquivo) e `featherbox/tools/ping/` (serviço em segundo plano).

## Regras para trabalho em paralelo

- Altere **somente** `featherbox/tools/<id>/`. Se faltar algo no núcleo ou em `featherbox/ui/api.py`,
  descreva a necessidade no seu relatório em vez de editar.
- Não importe outra ferramenta. De fora da pasta, use apenas `featherbox.ui.api`,
  `featherbox.core.tool.ToolService`, `featherbox.core.events.Event`,
  `featherbox.core.staging` (tipos/erros), `featherbox.core.media` (limites de entrada,
  obrigatórios em toda chamada ao ffmpeg ou ffprobe), `featherbox.core.images` (`FORMATS`,
  obrigatório em `formats=` de todo `Image.open` de arquivo do usuário) e
  `featherbox.services.deepseek` (modelos/erros).
- Não edite `pyproject.toml`, `requirements*.txt` da raiz nem o `.spec`: quem integra roda
  `scripts/lock.ps1`.
- Sem segredos, caminhos locais, e-mail ou dados reais em código, testes e documentação.

## Estrutura

```
featherbox/tools/minha_tool/
    __init__.py            # só docstring; nada pesado
    tool.toml              # manifesto (obrigatório)
    ui.py                  # classe da tela (subclasse de ToolPage)
    logic.py               # lógica sem Qt, testável e reaproveitável
    service.py             # opcional: trabalho em segundo plano
    requirements.txt       # opcional: dependências extras, uma por linha, versão fixa (==)
    README.md              # o que faz, entrada, saída, dependências, exemplo
    tests/test_minha_tool.py
    icon.svg               # opcional (usa stroke="currentColor"); ou um ícone embutido
```

O `id` é o nome da pasta: minúsculas, dígitos e `_`.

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

## Tela

```python
from featherbox.ui.api import Card, SaveButton, StatusLabel, ToolPage, button, row


class MinhaPagina(ToolPage):
    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)  # já cria título e descrição
        card = Card("Entrada")
        run = button("Gerar", "primary")
        run.clicked.connect(self.generate)
        card.body.addLayout(row(run))
        self.body.addWidget(card)
        self.save = SaveButton(ctx)  # obrigatório se gerar arquivo
        self.status = StatusLabel()
        self.body.addWidget(self.save)
        self.body.addWidget(self.status)
        self.body.addStretch(1)

    def generate(self):
        artifact = self.ctx.files.create("saida.txt", b"conteudo")
        self.save.set_artifact(artifact)

    def apply_params(self, params):  # opcional (busca inteligente)
        ...
```

A tela é criada na primeira abertura e mantida em cache. Ela já fica dentro de uma área rolável.
Componentes de `featherbox.ui.api`: `ToolPage`, `Card`, `button(texto, "primary"|"danger", icone)`,
`heading`, `subtitle`, `muted`, `row`, `StatusLabel`, `EmptyState`, `FileDropArea(extensions=[...],
multiple=True)` (sinal `files_selected`), `SaveButton`, `save_artifact`, `dialogs`, `restyle`,
`icons`, `theme.current()` (cores do tema ativo). Eventos (`Event`) emitidos de uma thread de
trabalho chegam aos ouvintes na thread da interface.
Use widgets padrão do Qt para o resto; não aplique cores fixas (o tema cuida disso).

## `ctx` (ToolContext)

| Membro | Uso |
|---|---|
| `ctx.files.create(nome, bytes)` | grava no staging e devolve `Artifact` |
| `with ctx.files.writing(nome) as caminho:` | para libs que escrevem em arquivo |
| `ctx.files.adopt(origem, nome)` | move uma saída já existente para o staging |
| `with ctx.files.temp_dir() as pasta:` | intermediários, apagados ao sair do bloco |
| `ctx.files.pending()`, `.save_to()`, `.discard()` | itens desta ferramenta |
| `ctx.data.get/set/delete(chave)` | valores persistentes (cifrados) |
| `ctx.data.add/put/item/items/remove(coleção, ...)` | registros persistentes (cifrados, no backup) |
| `ctx.settings` | configurações globais (somente leitura) |
| `ctx.confirm_change()` | chame após o usuário confirmar mudança de dados (dispara backup) |
| `ctx.run_async(corrotina, on_done, on_error)` | executa no loop da interface |
| `ctx.deepseek`, `ctx.deepseek_model` | cliente único de IA |
| `ctx.set_signal(nivel, texto)` / `ctx.clear_signal()` | indicador na sidebar e na bandeja |
| `ctx.notify(titulo, mensagem)` | notificação da bandeja |
| `ctx.service()` | instância do serviço desta ferramenta |
| `ctx.models_dir` | modelos baixados sob demanda (fora do git e do backup) |

**Regra de ouro:** nada gerado é persistente. Saída final vai para o staging (aparece na Lixeira) e
só vira arquivo do usuário pelo botão Salvar. Nunca grave em outros locais.

## Memória e travamentos

- Importe bibliotecas pesadas dentro das funções que as usam (ou em módulos só importados nelas).
- Nunca bloqueie a interface. Trabalho de CPU/IO:

```python
self.ctx.run_async(asyncio.to_thread(logic.converter, origem, destino), self.done, self.failed)
```

  Não toque em widgets dentro da thread; use os callbacks.
- Modelos muito pesados (ex.: Whisper) devem rodar em processo separado (`multiprocessing`), para a
  memória voltar ao sistema ao terminar.
- Executáveis externos: `subprocess` com lista de argumentos (nunca `shell=True` com entrada do
  usuário). Comandos só rodam por clique, mostrando o comando antes.

## IA (DeepSeek)

```python
from featherbox.services.deepseek import DeepSeekError


async def resumir(self, texto):
    result = await self.ctx.deepseek.chat(
        [{"role": "system", "content": "..."}, {"role": "user", "content": texto}],
        model=self.ctx.deepseek_model,  # reasoning_effort="low" é o padrão
    )
    return result.content


# self.ctx.run_async(self.resumir(texto), self.mostrar, lambda e: self.status.show_message(str(e), "error"))
```

`chat_json()` devolve JSON já interpretado (a mensagem precisa pedir JSON). Envie dados **somente**
por ação explícita do usuário e deixe claro na tela que o conteúdo vai para a DeepSeek. Não registre
prompts nem respostas em log. Trate a resposta como não confiável (não execute, não renderize HTML).

## Rede (HTTPS)

Use `httpx` com a verificação padrão: o núcleo faz o processo validar certificados pelo
repositório do Windows (`core/net.py`), o que cobre antivírus e proxies que inspecionam HTTPS.
**Nunca** desligue a verificação (`verify=False` e afins); um teste procura isso no código.

## Serviço em segundo plano

Subclasse `ToolService` (`is_active`, `set_active`, `on_settings_changed`, `shutdown`). Roda no loop
asyncio da interface. Deve começar desligado, sinalizar com `ctx.set_signal` enquanto ativo e parar
tudo em `shutdown`. Exemplo: `ping/service.py`.

## Dependências

Escreva em `requirements.txt` da pasta, com `==`. Na integração: `scripts/lock.ps1`,
`scripts/setup.ps1` e `scripts/gerar_avisos.py`; bibliotecas pesadas entram em `HEAVY_MODULES`
(`featherbox/selftest.py`). Instale com
`uv pip install --python .venv\Scripts\python.exe -r featherbox\tools\<id>\requirements.txt`.
Confira a **licença**: o projeto é MIT; não adicione GPL/AGPL (ex.: PySide6-Fluent-Widgets, PyMuPDF).
LGPL e executáveis externos (ex.: ffmpeg) precisam ser citados no seu relatório. Prefira poucas
dependências e versões publicadas há algumas semanas.

## Testes (definição de pronto)

```
.venv\Scripts\python.exe -m pytest featherbox/tools/minha_tool
.venv\Scripts\python.exe -m ruff check featherbox/tools/minha_tool
```

Fixtures do `conftest.py` da raiz: `services`, `tool_context("id")` (dados temporários), `qtbot`,
`fake_deepseek` (servidor local; passe `make_services(deepseek_base_url=fake_deepseek.url,
deepseek_api_key="chave-de-teste")`). Diálogos: `monkeypatch.setattr(dialogs, "ask_save_path", ...)`.

- [ ] caminho feliz e ao menos um erro/borda;
- [ ] APIs externas simuladas (nenhum teste usa rede ou chave real);
- [ ] teste manual pela interface: `.venv\Scripts\python.exe -m featherbox`
      (use `FEATHERBOX_DATA_DIR` apontando para uma pasta temporária);
- [ ] a dependência pesada não é importada antes de abrir a ferramenta;
- [ ] `README.md` da ferramenta escrito.
