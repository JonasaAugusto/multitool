# Revisor de regex e SQL (`regex_sql_review`)

Cole uma expressão regular ou uma query SQL: a DeepSeek explica em português, passo a passo, e
aponta problemas de lógica, desempenho e segurança, com uma versão sugerida. A regex também pode ser
testada no próprio computador, sem IA.

- **IA:** DeepSeek V4-Pro (`ai_model = "pro"`), com `reasoning_effort="high"`. **Revisar com IA** só
  mostra o texto exato que sairia; quem envia é **Enviar agora**. O conteúdo é tratado como dado, não
  como instrução (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Máscara:** senhas, chaves e tokens reconhecidos viram marcadores e voltam na resposta. E-mail,
  CPF, CNPJ, telefone e outros dados pessoais também, no SQL e no contexto. Na regex, só CPF, CNPJ, e-mail
  e telefone escritos por extenso, mesmo com escape (`123\.456\.789-09`): o que descreve um formato, como
  `\d{3}\.\d{3}` ou `[\w.]+@empresa\.com`, chega inteiro. Se o dado também faz parte do padrão (entre
  colchetes, com ponto sem escape ou seguido de repetição), a ferramenta avisa, e você decide: desmarque
  a máscara, ou use `--sem-mascara`, para enviar como está. Em `auto`, vale a regra do SQL se o trecho
  começa como SQL, e a da regex nos outros casos. Senha em
  `INSERT` sem a lista de colunas, em comentário ou em coluna de nome neutro escapa: leia a prévia.
- **Entrada:** trecho (até 20.000 caracteres), tipo (`auto`, `regex`, `sql`), banco ou motor,
  opções da regex e contexto opcionais.
- **Teste da regex:** texto de teste (casamentos, posições e grupos) e exemplos que devem e que não
  devem casar, um por linha. "Casar" é achar a regex em algum ponto do texto; use `^` e `$` para
  exigir a linha inteira. Roda em outro processo, encerrado se passar de 2 segundos num texto, e nada
  disso é enviado. Limites: regex de 2.000 caracteres, textos de 100.000 no total, 100 exemplos, 500
  casamentos.
- **Sugestão conferida:** a regex que a IA sugere passa pelo mesmo teste. Se é inválida, trava ou
  falha em algum exemplo, a tela diz qual e não a oferece para copiar. Só é dada como boa se passa em
  todos os exemplos e há pelo menos um que deve casar. O que ela casa a mais ou a menos no texto de
  teste aparece antes do botão de copiar.
- **Motor:** o `re` do Python. Para PCRE, JavaScript, Java, .NET ou Go o resultado pode mudar, e uma
  construção que só existe lá é recusada aqui; a tela avisa quando o motor não é o do Python.
- **SQL:** nunca é executado nem testado. Só há um aviso, pelo texto, de `DELETE` ou `UPDATE` sem
  `WHERE` na sugestão; a falta do aviso não quer dizer que é seguro.
- **Saída (`output_type`):** `texto` (análise e versão sugerida, com botões Copiar). Um passo que
  cita um trecho inexistente no original é marcado. A análise é uma opinião de IA: ausência de
  apontamentos não significa que o trecho é seguro.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `texto`, `tipo`, `dialeto` (só preenchem a tela).

## Exemplo

Entrada: `SELECT * FROM pedidos WHERE YEAR(criado_em) = 2026`

Esperado: explicação da consulta e aviso de que a função sobre a coluna costuma impedir o uso de
índice, com sugestão de filtro por intervalo de datas.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from regex_sql_review import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "tipo": "sql",
            "resumo": "Apaga todos os pedidos.",
            "passos": [{"trecho": "DELETE FROM pedidos", "explicacao": "Remove as linhas."}],
            "problemas": [
                {"severidade": "baixa", "descricao": "Sem transação."},
                {"severidade": "alta", "descricao": "Falta o WHERE.", "sugestao": "Filtre por id."},
            ],
            "versao_sugerida": "DELETE FROM pedidos WHERE id = :id",
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    request = logic.build_request("DELETE FROM pedidos", "sql", "PostgreSQL")
    try:
        result = await logic.review(MinhaIA(), None, request)
    except (logic.ReviewError, AIError) as error:
        print("A revisão falhou:", error)
        return
    print(logic.render(result))
    print("Sugestão:", result.suggestion)
    assert result.problems[0].description == "Falta o WHERE."  # os mais graves vêm primeiro
    print("Tokens:", result.usage.total_tokens)
    assert result.usage.total_tokens == 380


asyncio.run(main())
```

O quarto argumento de `build_request`, opcional, é o contexto: tabelas, índices, volume ou exemplos.
`request.sending()` traz o texto exato e as instruções que `review` envia, para mostrar antes. O
pedido vai com `reasoning_effort="high"`; se a sua IA não tem essa opção, ignore-a em `**options`.

Para testar uma regex e conferir a sugestão. As duas funções bloqueiam e abrem outro processo: chame
fora da thread da interface, num programa com a guarda `if __name__ == "__main__":`.

```text
from regex_sql_review import suggestion, tester

if __name__ == "__main__":
    print(tester.try_regex(r"(\d+)-(?P<ano>\d{4})", "nota 12-2026").matches)
    examples = tester.Examples(accept=("12", "345"), reject=("abc",))
    verdict = suggestion.verify(result, request.code, examples, flags=("i",))
    print(verdict.state, verdict.title, verdict.lines)  # verdict.usable: pode ser oferecida
```

Regex inválida, longa demais ou demorada levanta `RegexError` (`RegexTimeout` se estourou o tempo);
`cancel`, um `threading.Event`, encerra na hora.

O segundo argumento de `review` é o nome do modelo; `None` usa o padrão do cliente. Entrada vazia ou
grande demais levanta `ReviewError` já em `build_request`, antes de qualquer envio. Uma resposta
fora do formato também levanta `ReviewError`; falha de conexão, de chave ou do serviço levanta
`AIError`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O trecho e o contexto
saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.review(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m regex_sql_review.cli consulta.sql --tipo sql --dialeto PostgreSQL
python -m regex_sql_review.cli - --tipo regex --saida analise.txt --uso --sim < expressao.txt
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

A saída padrão traz a análise e, se houver, a versão sugerida e a conferência dela; tokens e erros
vão para o stderr. `--ver-envio` mostra o que sairia, sem enviar nem pedir chave. `--devem`,
`--nao-devem` e `--exemplo` indicam arquivos para conferir a sugestão e não são enviados. No
app a ferramenta usa o modelo Pro; fora dele vale o padrão do cliente (Flash), que
`--modelo deepseek-v4-pro` troca. Um arquivo existente só é trocado com `--substituir`.
`DEEPSEEK_BASE_URL` muda o endereço da API.

Para só testar uma regex, sem IA e sem chave:

```text
python -m regex_sql_review.cli testar --regex "(\d+)-(\d{4})" --exemplo texto.txt
python -m regex_sql_review.cli testar --regex "^\d+$" --devem bons.txt --nao-devem ruins.txt
```

Cada casamento sai numa linha: posições, trecho e grupos, separados por tabulação. O código de saída
é 0 mesmo sem casamento, e 1 se a regex é inválida, estourou o tempo ou falhou em algum exemplo. Um
arquivo de nome `testar` é indicado como `./testar`.

A tela, com os requisitos dela instalados, abre com `python -m regex_sql_review.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/regex_sql_review
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
