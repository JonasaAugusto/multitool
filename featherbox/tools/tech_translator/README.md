# Tradutor técnico PT↔EN (`tech_translator`)

Traduz entre português e inglês sem enviar nem mudar o que é técnico: código, links, caminhos e
variáveis viram marcadores antes do envio e voltam idênticos. O que não voltar é avisado.

- **IA:** DeepSeek Flash. **Revisar envio** mostra o texto exato; só **Enviar agora** o manda para
  fora do computador. O texto é tratado como dado: ordens escritas nele são traduzidas, não
  obedecidas (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Entrada:** texto (até 200.000 caracteres), sentido (`auto`, `pt-en`, `en-pt`), contexto e
  glossário opcionais. Com `auto`, o idioma é reconhecido neste computador, pelo primeiro bloco.
- **Saída (`output_type`):** `texto` (editável, com botão Copiar). A tradução não é gravada em disco.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `texto`, `direcao` (só preenchem a tela).

## O que é protegido

Blocos entre cercas (``` ou ~~~), código entre crases, links, e-mails, caminhos do Windows e do Linux,
arquivos com extensão conhecida, `{nome}`, `${VAR}`, `$VAR`, `%VAR%`, `%s`, `{{ x }}`, `--opcao`,
`snake_case`, `camelCase`, `NomeDeClasse`, `funcao()` e tags HTML. Senhas, chaves e tokens
reconhecidos são sempre mascarados; CPF, telefone e outros dados pessoais também, a não ser que você
desmarque a caixa. Nomes de pessoas e endereços não são reconhecidos: leia a prévia.

Depois da resposta, a ferramenta confere e avisa:

- trecho protegido que sumiu ou se repetiu, e marcador inventado pela IA, que é retirado;
- número que não voltou escrito igual (1.000 e 1,000 são diferentes);
- parágrafos ou itens de lista a menos, parágrafos a mais, tamanho estranho e texto que parece ter
  voltado sem tradução;
- termo do glossário que aparece menos vezes na tradução do que no original;
- trechos ou números que trocaram de ordem ("Confira a ordem"). A outra língua pode pedir a troca, então
  esse aviso também aparece em traduções certas: foram 5 em 30 numa lista feita para medir.

Linhas que parecem código fora de cercas e crases são apontadas antes do envio, e a caixa **Proteger
essas linhas** (ou `--proteger-linhas`) as deixa como estão. A regra é simples e não acha tudo.

**Traduzir comentários do código** vem desligado: o padrão é o código intacto. Ligado, só o texto dos
comentários de `#`, `//`, `--` e `/* */` dos blocos entre cercas é enviado. Se a resposta mudar
qualquer outra parte do código, o trecho inteiro fica no original, com aviso.

O que não é percebido: código sem cercas que não parece código, nome de uma palavra só (`total`) e frase
traduzida com o sentido errado. O texto de atributos
de HTML (`title="..."`) não é traduzido.

## Textos longos

O texto é dividido em blocos de até 8.000 caracteres, sem cortar código, e vai um pedido por bloco; a
prévia diz quantos são. Cada pedido leva também o fim do bloco anterior, para dar continuidade. Um
bloco que falhou ou foi interrompido fica no original, entre `[não traduzido]` e `[fim do trecho não
traduzido]`. **Refazer o que faltou** envia só esses; o que já chegou não é pago de novo. Isso vale
enquanto a tela está aberta: a tradução em andamento não é guardada.

**Refazer os N com aviso** é outro botão: envia de novo, em novos pedidos pagos, os blocos já traduzidos em
que algo se perdeu, se repetiu, foi inventado ou mudou. Avisos só de glossário ou de ordem não contam. A
tradução anterior de cada bloco só sai quando a nova chega inteira, e **Voltar à tradução anterior** a traz de
volta, com o que você tinha editado. Só a última versão anterior fica guardada.

## Glossário

Um termo por linha, português antes do igual: `fila = queue`. Vale nos dois sentidos, até 500 termos.
Só vão no pedido os termos que aparecem no bloco. A conferência conhece singular e plural comuns; verbo
conjugado ou pronome no lugar do termo dá alarme falso. No Featherbox, o glossário salvo fica cifrado
com os dados da ferramenta. Fora dele, some ao fechar, ou fica no arquivo de `--dados`, **sem cifrar**.

## Exemplo

Entrada: `Faz o rollback do deploy antes de abrir o pull request.`

Saída esperada (aproximada): `Roll back the deploy before opening the pull request.`

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio

from featherbox_kit.ai import AIError, ChatResult, Usage
from tech_translator import glossary, logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. A resposta é só o texto traduzido, com os marcadores.
        request = messages[-1]["content"]
        mark = request[request.index("[[CODIGO-") :].split("]]")[0] + "]]"
        return ChatResult(f"The queue is full. Run {mark}.", usage=Usage(300, 80, 380))


async def main():
    terms = glossary.parse_lines("fila = queue")
    job = logic.prepare("A fila está cheia. Rode `limpar --tudo`.", "pt-en", terms=terms)
    print(logic.preview(job).text)  # o texto exato que sairia
    received = {}  # o que chegou; para retomar, passe-o de novo a translate
    try:
        result = await logic.translate(
            MinhaIA(),
            None,
            job,
            received,
            on_block=lambda i, block, usage: received.update({i: block}),
        )
    except (logic.TranslationError, AIError) as error:
        print("A tradução falhou:", error)
        return
    print(result.text)
    assert result.text == "The queue is full. Run `limpar --tudo`."
    assert not result.warnings and not result.truncated and result.usage.total_tokens == 380


asyncio.run(main())
```

`prepare` protege, divide e monta as mensagens sem enviar; `preview` e `translate` usam as mesmas.
Entrada vazia, grande demais ou só com código levanta `TranslationError` ali, antes de qualquer envio.
As opções são `terms`, `comments` (traduzir comentários), `personal` (mascarar dados pessoais) e
`protect_lines` (não enviar as linhas de `job.loose`, que parecem código sem cercas). Para refazer blocos com
aviso, passe `again=logic.doubtful(received)` a `preview` e a `translate`.

Em `translate`, o segundo argumento é o nome do modelo; `None` usa o padrão do cliente. `result.warnings`
traz o que a conferência achou. `result.truncated` diz que falta algum bloco: ele tem `text` igual a
`None` em `result.blocks` e está no original em `result.text`. Se nenhum bloco deu certo, `translate`
levanta `AIError`, com a mensagem do primeiro erro. `glossary.load` e `glossary.store` guardam os termos em
qualquer `featherbox_kit.data.DataStore`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O texto e o contexto saem
do computador, já com os marcadores:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.translate(client, None, job)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m tech_translator.cli LEIAME.md --direcao pt-en --saida README.md
python -m tech_translator.cli LEIAME.md --ver-envio
python -m tech_translator.cli - --glossario termos.txt --traduzir-comentarios --uso --sim < texto.txt
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

A saída padrão traz só a tradução; avisos, tokens e erros vão para o stderr. `--ver-envio` mostra o que
sairia e termina, sem chave e sem enviar. Se faltar algum bloco, o texto parcial é entregue e o código de
saída é 1; rodar de novo refaz tudo, porque a linha de comando não guarda o que já veio. `--sem-mascara`
libera os dados pessoais, menos o e-mail, protegido como um link. `--modelo` troca o modelo. Um arquivo
existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m tech_translator.ui`. Para guardar o
glossário, use `python -m tech_translator.ui --dados termos.json`: **esse arquivo não é cifrado**.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/tech_translator
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
