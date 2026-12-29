# Como criar uma ferramenta

Este é o **contrato**. Uma ferramenta é uma pasta em `featherbox/tools/<id>/`. Ela aparece no
Início, na barra lateral, na busca e no build sem editar nenhum arquivo fora da pasta, e pode ser
levada para outro projeto com um comando. Modelos prontos:

- `qr_code`: caso simples, gera um arquivo;
- `proofreader`: usa IA recebida por parâmetro;
- `ping`: dados salvos e serviço em segundo plano;
- `cofre_senhas`: senhas, com bloqueio automático e cópia protegida;
- `transcricao`: modelo local, download e processo separado.

## Regras para trabalho em paralelo

- Altere **somente** `featherbox/tools/<id>/`. Mudança em `featherbox_kit/` ou no núcleo é feita por
  quem integra: descreva a necessidade no seu relatório em vez de editar.
- Não edite `pyproject.toml`, `requirements*.txt` da raiz nem o `.spec`. Quem integra atualiza os
  extras e os locks.
- Não importe outra ferramenta. Código comum vai para o kit.
- A ferramenta **não importa `featherbox`**, nem na tela. Só `tests/test_ui.py` pode.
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
accepts = ["audio"]                 # só se a tela tiver receive_file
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
- Arquivo existente só é trocado com `--substituir`, e o de entrada nunca é a saída
  (`featherbox_kit.files.same_file`).
- `featherbox_kit.cli` cuida do que se repete: UTF-8 mesmo com a saída redirecionada no Windows,
  `--saida`, `--substituir`, mensagens de erro e Ctrl+C. Em trabalho demorado, `cli.follow` mostra o
  andamento.
- Chave de API só por variável de ambiente, nunca por argumento. A ajuda avisa o que sai do
  computador.

```python
"""Contador pela linha de comando: ``python -m minha_tool.cli "um texto"``."""

from __future__ import annotations

import argparse

from featherbox_kit import cli

from . import logic


def main(argv: list[str] | None = None) -> int:
    cli.setup_streams()
    parser = argparse.ArgumentParser(description="Conta as palavras de um texto.")
    parser.add_argument("texto", help='texto a contar; "-" lê da entrada padrão')
    cli.add_output(parser)  # --saida e --substituir
    args = parser.parse_args(argv)

    def action() -> None:
        cli.check_output(args)  # recusa cedo um destino que não poderia ser gravado
        text = cli.read_text("-") if args.texto == "-" else args.texto
        cli.write_output(args, f"{logic.count(text)}\n")

    return cli.run(action, logic.InputError)


if __name__ == "__main__":
    raise SystemExit(main())
```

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
| `ctx.files.writing(nome)` | o mesmo, com um caminho para gravar dentro de um `with` |
| `ctx.files.adopt(arquivo, nome=None)` | move para lá um intermediário já pronto |
| `ctx.files.temp_dir()` | pasta para intermediários, apagada ao fim do `with` |
| `ctx.files.get(id)`, `.save_to(id, destino)`, `.discard(id)` | itens criados pela ferramenta |
| `ctx.files.saving_to(destino, replace=False)` | grava direto no destino; veja [abaixo](#gravação-direta-no-destino) |
| `ctx.can_send("audio")`, `.send_file("audio", caminho, nome)` | [entrega um arquivo](#entregar-um-arquivo-a-outra-ferramenta) a quem o recebe |
| `ctx.unsaved_note` | frase que diz o que acontece com o arquivo não salvo; mostre-a perto do Salvar |
| `ctx.data` | [dados salvos](#dados-salvos): no app, cifrados; fora, na memória ou num JSON |
| `ctx.data_restored` | evento: um backup trocou os dados; `subscribe(função)` devolve quem cancela |
| `ctx.settings` | preferências; leia com `getattr(ctx.settings, "nome", padrão)`, pois fora do app faltam |
| `ctx.service()` | [serviço](#serviço-em-segundo-plano) do app; fora dele, `None` |
| `ctx.confirm_change()` | chame ao confirmar uma mudança de configuração: no app, dispara o backup |
| `ctx.run_async(corrotina, on_done, on_error)` | executa no laço da interface e devolve a tarefa |
| `ctx.ai`, `ctx.ai_model` | cliente de IA e nome do modelo, para repassar à lógica |
| `ctx.models_dir` | modelos baixados sob demanda |
| `ctx.set_signal(nivel, texto)`, `ctx.clear_signal()` | `ok`, `warn`, `error` ou `busy` |
| `ctx.notify(titulo, mensagem)` | aviso na bandeja ou na janela avulsa |

Só no app existem `ctx.app` e `ctx.files.pending()`: use-os apenas nos testes de tela.

O texto que aparece na tela também tem de valer nos dois lugares: nada de "Configurações", ".env" ou
"Lixeira". Quem sabe a frase certa é o contexto (`ctx.unsaved_note`) ou o cliente de IA; um teste
(`tests/test_avisos.py`) procura essas palavras.

`StandaloneContext` aceita `ai=`, `ai_model=`, `models_dir=`, `data=` e `settings=`. Se a ferramenta baixa modelos, defina
`default_models_dir()` em `logic.py`, sem argumentos obrigatórios: o README exportado passa a
usá-la, e tela e linha de comando acham o mesmo modelo.

**Regra de ouro:** nada gerado é persistente. A saída da tela vai para a área temporária (no app,
aparece na Lixeira) e só vira arquivo do usuário pelo botão Salvar. Na linha de comando, quem grava
é o usuário, com `--saida`.

### Gravação direta no destino

`ctx.files.saving_to(destino)` não deixa cópia na área temporária nem na Lixeira. Serve para o que
não pode sobrar no app, como um arquivo decifrado, ou para o que é grande demais para copiar. **Só
depois de o usuário escolher o destino**, no diálogo ou no próprio botão:

```text
path = dialogs.ask_save_path(self, "relatorio.pdf")
if path:
    with ctx.files.saving_to(path, replace=True) as partial:  # o diálogo já perguntou se troca
        logic.write(partial)
```

O caminho entregue é parcial, na pasta do destino; o nome final só aparece se o bloco terminar bem.
Sem `replace=True`, um arquivo existente levanta `FileExistsError`. Nos demais casos, use `create` ou
`writing`.

### Arquivos do usuário

Nenhuma ferramenta altera, move, renomeia ou apaga o arquivo original: o resultado é sempre um
arquivo novo.

**A única exceção é a ferramenta Renomear em lote (`renomear_lote`)**, porque renomear uma cópia não
resolveria o problema. Ela, e só ela, pode mexer nos arquivos no lugar, e apenas se:

- a tela mostrar antes a prévia completa, com o nome atual e o novo de cada arquivo;
- nada mudar sem um clique dado depois dessa prévia; se a pasta mudou nesse meio-tempo, a prévia é
  refeita;
- der para desfazer a última renomeação;
- nenhum arquivo for sobrescrito: conflito de nome é apontado na prévia e barra a operação;
- só o nome mudar, nunca o conteúdo nem a pasta.

Outra ferramenta que precise disso exige mudar este contrato antes do código.

### Entregar um arquivo a outra ferramenta

Uma ferramenta pode mandar um arquivo para outra sem conhecê-la: quem envia só diz o tipo, e o app
escolhe quem recebe pelo manifesto. O único tipo, por enquanto, é `"audio"` (som, ou vídeo com som).

```python
# Quem envia
self.send_button.setVisible(self.ctx.can_send("audio"))  # em on_show e ao atualizar a tela


def send(self) -> None:  # clique do botão
    try:
        self.ctx.send_file("audio", self.path, "Entrevista.m4a")
    except HandoffError as error:
        self.status.show_message(str(error), "warn")


# Quem recebe; no tool.toml, antes de [params]: accepts = ["audio"]
def receive_file(self, offer: FileOffer) -> None:
    if self._busy():
        raise HandoffError("Já há um trabalho em andamento. Espere terminar ou cancele.")
    self.set_source(offer.path, offer.name)
```

- **Só por clique.** `send_file` troca de tela: nunca o chame de `apply_params`, de um serviço ou
  depois que o usuário já saiu da sua tela.
- **Receber só preenche.** `receive_file` não inicia, não baixa e não envia nada. O app não impede:
  teste isso na ferramenta.
- **O arquivo continua de quem ofereceu.** Quem recebe só lê, não move nem apaga, e confere de novo
  ao usar, porque ele pode ter sumido. Quem envia o mantém enquanto puder estar em uso; não ofereça
  um arquivo de `temp_dir()`, que some no fim do `with`.
- **Recusa é `HandoffError`**, com a mensagem pronta para mostrar: trabalho em andamento, resultado
  que se perderia, formato não aceito. A tela de quem enviou volta a aparecer, e o arquivo continua
  lá. Qualquer outro erro vira uma mensagem genérica.
- **Não cite a outra ferramenta** no código nem no manifesto. Na tela, diga o que acontece, como
  "Transcrever o áudio".
- Se mais de uma aceitar o tipo, recebe a de menor `order`. Sem ninguém para receber, `can_send` é
  falso: esconda o botão. Fora do app é sempre assim, a menos que `StandaloneContext` ganhe um
  `on_file`.
- Nome e caminho não vão para o log; o `repr` do `FileOffer` já os omite.

## O kit

`featherbox_kit` acompanha a ferramenta exportada, só com os módulos que ela usa.

| Módulo | Quando usar |
|---|---|
| `ai` | contrato de IA: `AIClient`, `ChatResult`, `Usage`, `ask_json`, `run_batch` (vários pedidos, guardando cada resposta), `AIError` e derivadas, como `IncompleteError` (a IA parou no meio) |
| `outgoing` | o que sai do computador: `protect` (máscara que se desfaz), `sending` (a prévia) e a conferência dos marcadores na volta |
| `ai_cost` | estimativa de tokens, teto do custo e a única tabela de preços da DeepSeek |
| `deepseek` | `DeepSeekClient`, o cliente pronto; só no `cli.py` e nos testes |
| `media` | áudio e vídeo pelo ffmpeg. Toda entrada passa por `input_arguments` (ou `INPUT_LIMITS`): limitar só os protocolos não basta |
| `h264` | vídeo H.264 na placa de vídeo, como opção desligada por padrão: `choose` (só oferece o codificador que passar num teste real), `hardware_arguments` e `with_fallback` (refaz no libx264 se a placa falhar). Na tela, `qt.hardware_option.HardwareOption` |
| `inference` | modelo ONNX na CPU: `open_session`, `available_memory`, `limit_memory` e `is_out_of_memory`; o processo separado é o de `processes` |
| `gpu` | modelo ONNX na placa de vídeo (NVIDIA, AMD e Intel), com um complemento opcional da Microsoft baixado a pedido: `locate`, `install`, `open_session` (só no processo separado) e `with_fallback` (refaz no processador se a placa falhar). Na tela, `qt.gpu_card.GpuCard`; no terminal, `cli_gpu` |
| `images` | `FORMATS` e `HINT`: todo `Image.open` de arquivo do usuário leva `formats=`, senão o Pillow tenta dezenas de leitores pelo conteúdo |
| `programs` | `find_program` e `run_program`: ffmpeg e outros executáveis, com andamento e cancelamento. No Windows terminam junto com o app, mesmo se ele cair: não use para abrir algo que deva continuar depois, como o Explorer |
| `download` | `fetch`: modelos com revisão fixa, retomada, espaço em disco e SHA-256 |
| `files` | `FileError`, `saving_to` (não deixa arquivo pela metade), `check_destination`, `same_file`, `exclusive` (trava entre programas) |
| `handoff` | `FileOffer` e `HandoffError`: arquivo oferecido a outra tela, conferido ao ser criado |
| `cli` | entrada, saída, erros e andamento da linha de comando |
| `cli_ai` | `--modelo`, `--uso`, `--ver-envio`, `--sim`, confirmação do envio (`confirm_sending`), aviso de privacidade e cliente com a chave do ambiente |
| `data` | `DataStore`, `MemoryData` e `JsonData`: dados salvos |
| `service` | `ToolService`: serviço em segundo plano |
| `events` | `Event`: observador sem Qt, para o serviço avisar a tela |
| `processes` | `run_process`: trabalho pesado em outro processo, com mensagens e cancelamento; `run_pool`: várias tarefas ao mesmo tempo, cada uma num processo, com teto de memória |
| `net` | `fetch` e `parse_url`: página informada pelo usuário, só de endereço público |
| `prompts` | `Isolation`, `as_text` e `as_texts`: texto não confiável e resposta da IA |
| `chunks` | `split_text`: divide sem perder nada e sem cortar bloco de código |
| `textdiff` | `diff` e `apply`: mudanças para aceitar uma a uma, até 100 mil caracteres e 5 mil linhas |
| `quotes` | `find_quote`, `count_quote` e `unsupported_numbers`: a citação da IA está mesmo no texto? E o número da frase, está no trecho? |
| `sensitive` | `find_sensitive`: aponta segredos antes do envio; é aviso, não garantia |
| `passwords` | `generate` (sorteio seguro) e `check_new` (regra para senha nova); sem Qt |
| `ocr` | texto de imagens, sem internet, em processo separado |
| `transcription` | motor Whisper em processo separado (`runner`, `model`, `audio`, `system`, `cuda`); `model.shared_dir` acha a pasta do modelo comum às ferramentas, para não baixar 2,9 GB de novo |
| `qt.widgets`, `qt.icons`, `qt.theme` | peças de tela; só em `ui.py` |
| `qt.dialogs` | avisos, confirmação e escolha de arquivo. `offer_to_save` pergunta antes de perder uma resposta paga e não salva; `save_content` pede o destino e grava |
| `qt.password_field` | `PasswordField`: campo com botão de mostrar; `take()` lê e esvazia, `wipe()` só esvazia |
| `qt.clipboard` | `SecretClipboard`: copia um segredo fora do histórico do Windows e o apaga no fim do prazo |
| `qt.ai_panel` | `AIPanel`: privacidade, prévia, enviar, cancelar, andamento, tokens e custo |
| `qt.model_card` | `ModelCard`: tamanho, licença, origem, baixar, cancelar e remover um modelo. `shared=True` avisa que outras ferramentas usam o mesmo arquivo; sem `remove`, o botão de remover não aparece |
| `qt.edits_view` | `EditsView`: lista de mudanças para aceitar ou recusar uma a uma |
| `qt.host` | `StandaloneContext` e `run_page`: a tela fora do app |

Programa externo, processo separado, download de modelo e regra de endereço público têm uma
implementação só, a do kit; `tests/test_modularidade.py` recusa cópias.

## Ferramenta com IA

Modelo pronto: `proofreader`. Vale para a tela e para a linha de comando.

- **Prévia e clique.** Monte as mensagens uma vez, passe-as a `sending` e envie essas mesmas listas. Na
  tela, `AIPanel.propose` mostra e só "Enviar agora" envia; abrir a tela, `apply_params`, trocar opção e
  restaurar backup nunca enviam. Mudou a entrada, chame `withdraw`.
- **Na linha de comando também.** `add_preview` e `add_confirmation` criam `--ver-envio`, `--sem-mascara`
  e `--sim`. Depois de `client_or_env` e antes de cada envio, `confirm_sending(prévia, yes=args.sim)`
  mostra o texto e pergunta; sem ninguém no terminal e sem `--sim`, nada sai. `note` acrescenta um
  aviso logo antes da pergunta, como o custo máximo.
- **Máscara.** `protect` no texto inteiro, antes de dividir. Ela reconhece formatos, não significados:
  nomes e endereços passam, e por isso a prévia é obrigatória.
- **Texto do usuário é dado.** Vai isolado por `Isolation`, em mensagem `user`. Isso reduz a injeção, não
  a elimina.
- **Confira a resposta no código.** O que a IA omitiu, inventou ou alterou vira aviso na tela e no stderr.
  Mostre-a como texto puro; ela nunca executa, grava num destino do usuário ou abre link.
- **Resposta incompleta não é sucesso.** Use `require_complete` ou `is_complete` em texto puro; `ask_json`
  já confere.
- **Nada de refazer sozinho.** Todo pedido é pago: guarde o que chegou, inclusive ao cancelar, e ofereça
  um botão para pedir só o que falta, com a própria prévia.
- **Pago não se perde calado.** Ao fechar ou trocar a entrada com uma resposta não salva, pergunte com
  `dialogs.offer_to_save`. O Windows encerrando a sessão não espera: ali não há pergunta.
- **Custo é teto.** O valor é estimado pelo preço de pico, e a resposta é cobrada à parte.
- **Log.** Em erro inesperado, só o tipo. Texto do usuário, pedido e resposta não são registrados.

### Citação conferida

Quando a resposta diz de onde tirou algo, peça à IA o trecho copiado e confira com `quotes.find_quote`,
só no texto da página, da fala ou da resposta indicada. Exemplos: `pdf_summary/proof.py` e
`ata_reuniao/verify.py`.

- **O que prova:** aquelas palavras estão naquele lugar do original.
- **O que não prova:** que a conclusão da IA está certa, que nada ficou de fora ou que o próprio texto diz a
  verdade. Um trecho verdadeiro pode acompanhar uma interpretação errada; por isso, mostre os dois.
- Trecho curto demais, só parecido ou ausente é "não conferido": mostre assim, sem corrigir nem esconder.
- `unsupported_numbers` aponta o número da frase que não está no trecho. É um aviso, não um veredito.

### Microfone

Só `interview_simulator` usa. Ferramenta que grava som segue as mesmas regras:

- **Só por clique.** Abrir a tela, `apply_params`, baixar modelo e restaurar backup nunca ligam o aparelho.
- **Sinal antes do som.** A faixa na tela e `ctx.set_signal` aparecem antes de abrir o aparelho e só somem
  depois que ele desliga. Se o Windows não confirmar o desligamento, diga isso em vez de apagar o sinal.
- **Desliga sozinho** ao terminar, ao dar erro, no limite de tempo e quando ninguém vê a faixa: outra
  ferramenta, janela minimizada ou fechada.
- **Áudio temporário e só na memória,** nunca em arquivo nem no log. Apague-o quando virar texto e diga na
  tela por quanto tempo ele fica se a transcrição falhar. O som não sai do computador.
- **Nos testes, sempre falso.** Troque a classe do aparelho; `tests/test_ia_fase7.py` falha se ela for aberta
  sem clique.

## Memória e travamentos

- Nunca bloqueie a interface. Trabalho de CPU ou disco vai para uma thread:

```text
self.ctx.run_async(asyncio.to_thread(logic.converter, origem, destino), self.done, self.failed)
```

  Não toque em widgets dentro da thread; use os callbacks.
- Modelo muito pesado roda em processo separado, por `run_process`, para a memória voltar ao sistema.
  Exemplo: `featherbox_kit/ocr/runner.py`. O programa que chama precisa da guarda
  `if __name__ == "__main__":`.
- Nesse processo, chame `limit_memory` logo no início, antes de importar numpy e onnxruntime. Só nele:
  no processo principal, o teto valeria para o app inteiro.
- Entrada de áudio e vídeo sempre por `media.input_arguments`, que impede um arquivo de abrir outros.
- O ffmpeg roda sempre a partir do processo principal, nunca dentro do processo do modelo: assim o
  cancelamento encerra os dois, e o teto de memória do modelo não vale para ele.
- Executável externo: `run_program`, com lista de argumentos. Ele recusa `.bat` e `.cmd`, porque o
  Windows os abre pelo `cmd.exe`, que leria os argumentos como comandos; não contorne isso.
- A exceção é `snippets/runner.py`, que existe para rodar no terminal o comando escrito pelo usuário:
  é o único arquivo de ferramenta que usa `subprocess`, e só depois de mostrar o comando e receber o
  clique.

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
  O `AIPanel` já faz o botão, o cancelamento e os tokens.
- Falta de chave: `require_key(self.ctx.ai)` usa a mensagem do próprio cliente.
- Na linha de comando: `main(argv=None, client=None)`, com `cli_ai.add_ai` e
  `cli_ai.client_or_env(client)`, que lê `DEEPSEEK_API_KEY`. Exemplo: `proofreader/cli.py`.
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
delimite-o com `Isolation`, como em `proofreader/logic.py`. Valide a resposta; não a execute nem renderize HTML.

## Rede (HTTPS)

Use `httpx` com a verificação padrão: o núcleo faz o processo validar certificados pelo
repositório do Windows (`core/net.py`), o que cobre antivírus e proxies que inspecionam HTTPS.
**Nunca** desligue a verificação (`verify=False` e afins); um teste procura isso no código.

Endereço digitado pelo usuário vai por `featherbox_kit.net.fetch`: ele recusa rede interna em cada
redirecionamento, limita o tamanho e se conecta ao IP que conferiu. Exemplo: `paleta_site/fetch.py`.

## Dados salvos

`ctx.data` guarda valores simples e coleções de registros. É um `featherbox_kit.data.DataStore`: no
app, o banco cifrado; fora dele, `MemoryData`, que some ao fechar, ou `JsonData`, um arquivo que o
usuário escolhe. A lógica recebe o armazenamento por parâmetro:

```python
from featherbox_kit.data import DataStore

COLLECTION = "contagens"  # publicado: não muda mais


def save(data: DataStore, text: str, total: int) -> str:
    return data.add(COLLECTION, {"texto": text, "total": total})


def saved(data: DataStore) -> list[tuple[str, dict]]:
    return data.items(COLLECTION)  # pares (id, valor), do mais antigo para o mais novo
```

- Há também `get`, `set` e `delete` (chave e valor) e `put`, `item` e `remove` (registro pelo id). Os
  valores são dados JSON; `None` equivale a não haver registro.
- **Nome de coleção, chave e formato do valor nunca mudam depois de publicados**: os dados e os
  backups de quem já usa dependem deles. Precisa de outro formato? Continue lendo o antigo.
  `tests/test_dados_salvos.py` confere isso com um backup da v0.1; nunca o altere.
- Só guarde o que o usuário mandou guardar, e diga na tela onde fica. **`JsonData` não é cifrado**:
  avise na ajuda do `--dados`. Senha só entra nele já cifrada pela ferramenta, como no `cofre_senhas`.
- Um backup pode trocar os dados com a tela aberta. Recarregue e cancele a inscrição ao sair:

```text
self._unsubscribe = ctx.data_restored.subscribe(self.refresh)  # no __init__
self._unsubscribe()  # no shutdown()
```

- `JsonData` levanta `FileError`, sem gravar, se o arquivo estiver ilegível ou se outro programa não o
  soltar em 5 segundos: mostre a mensagem.
- Vai gravar conforme o que leu? Ponha as duas coisas em `with data.transaction():`. Ninguém grava no
  meio, e um erro desfaz tudo. Atualize a tela depois do `with`, que é quando a gravação acontece, e
  não espere pelo usuário nem pela rede dentro dele. Exemplo: `cofre_senhas/logic.py`.
- Vários programas podem usar o mesmo JSON no mesmo computador. Entre computadores não há garantia: a
  trava não passa pela sincronização (OneDrive, Dropbox), e em pasta de rede depende do servidor.
- Na tela avulsa, `--dados arquivo.json` abre com `StandaloneContext("minha_tool",
  data=JsonData(caminho))`; sem a opção, nada vai para o disco. Exemplo: o fim de `ping/ui.py`.

## Senhas e segredos

Vale para senha, chave, token e texto decifrado:

- **Linha de comando:** a senha vem de `getpass`, que não a mostra, ou da entrada padrão, por uma opção
  explícita. Nunca por argumento nem por variável de ambiente criada pela ferramenta: outros programas
  e o histórico do terminal os veem. A chave da API de IA continua como em [IA](#ia).
- **Tela:** `PasswordField`, lido com `take()` ao usar. No `shutdown()`, chame `wipe()` nos campos.
- **Copiar:** sempre `SecretClipboard`. A cópia comum vai para o histórico do Windows (Win+V) e pode ir
  para a nuvem. Chame `clear_now()` no `shutdown()`: o prazo só corre enquanto a tela existir.
- **Gravar:** nada decifrado passa por `ctx.files.create`, `writing`, `adopt` ou `temp_dir`, que deixam
  cópia legível na Lixeira ou na pasta temporária. Use `ctx.files.saving_to`, no destino que o usuário
  escolheu.
- **`on_error` é obrigatório** em todo `ctx.run_async`: sem ele, o app registra a exceção inteira, com
  o que houver na mensagem.
- **Mensagens de erro e log sem o valor.** De um erro inesperado, mostre e registre só o tipo:
  `type(error).__name__`.
- Segredo também não vai para `repr`, nome de arquivo, `ctx.settings`, `[params]` nem IA. Se o texto
  que o usuário manda para a IA pode ter um, confira antes com `find_sensitive`.
- Criptografia só com `cryptography` e formato já publicado; sorteio, com `secrets`, nunca `random`.
- Senha criada pelo usuário passa por `check_new`, e a tela avisa, antes, que senha perdida não tem
  recuperação.

`tests/test_seguranca_fase3.py` usa as ferramentas de segurança com segredos inventados e os procura no
log, na Lixeira, no banco, nas pastas temporárias e no backup decifrado. Ferramenta nova que lide com
segredos entra nele: quem integra faz isso.

## Serviço em segundo plano

Trabalho que continua com a janela na bandeja fica em `service.py`, numa subclasse de
`featherbox_kit.service.ToolService`, declarada em `service` no `tool.toml`:

```python
from featherbox_kit.events import Event
from featherbox_kit.service import ToolService


class MeuServico(ToolService):
    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.changed = Event()  # a tela se inscreve para se atualizar
        self._active = False

    def is_active(self) -> bool:
        return self._active

    def set_active(self, active: bool) -> None:  # também usado pela bandeja
        self._active = active
        if active:
            self.ctx.set_signal("ok", "Meu serviço ligado")
        else:
            self.ctx.clear_signal()
        self.changed.emit()

    def shutdown(self) -> None:
        self.set_active(False)
```

No app há um serviço só, que sobrevive à tela. Fora dele, a tela cria o próprio e o encerra:

```text
service = ctx.service()
self._own_service = service is None  # guarde antes: só o próprio é encerrado pela tela
self.service = service or MeuServico(ctx)

def shutdown(self):
    if self._own_service:
        self.service.shutdown()
```

- Sem Qt no `service.py`. Ele roda no laço asyncio da interface: nada que bloqueie.
- Começa desligado, sinaliza com `ctx.set_signal` enquanto ativo e para tudo em `shutdown`.
- `on_settings_changed(chaves)` avisa que uma preferência mudou no app.

Exemplo: `ping/service.py`, com a tela em `ping/ui.py`.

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
o PySide6 e abre a página sem mostrar janela. Sem ids, verifica todas. Ele baixa
pacotes, então precisa de internet ou do cache do uv. A parte rápida, sem rede, roda nos testes:
`tests/test_modularidade.py`.

`scripts/ferramentas_pendentes.txt` está vazio e assim deve ficar: só serve para trazer um código
antigo aos poucos, sem o portão reprovar o repositório. Ferramenta nova não entra nele.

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
