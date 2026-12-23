# Revisor de regex e SQL (`regex_sql_review`)

Cole uma expressão regular ou uma query SQL: a DeepSeek explica em português, passo a passo, e
aponta problemas de lógica, desempenho e segurança, com uma versão sugerida.

- **IA:** DeepSeek V4-Pro (`ai_model = "pro"`), com `reasoning_effort="high"`. O conteúdo só é
  enviado ao clicar em **Revisar** e sai do computador. É tratado como dado, não como instrução
  (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Entrada:** trecho (até 20.000 caracteres), tipo (`auto`, `regex`, `sql`), banco ou motor e
  contexto opcionais.
- **Saída (`output_type`):** `texto` (análise e versão sugerida, com botões Copiar).
- **Segurança:** nada do que é colado ou sugerido é executado ou compilado pelo app. A análise é
  uma opinião de IA: ausência de apontamentos não significa que o trecho é seguro.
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
    messages = logic.build_messages("DELETE FROM pedidos", "sql", "PostgreSQL")
    try:
        result = await logic.review(MinhaIA(), None, messages)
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

Nada é executado nem compilado. O quarto argumento de `build_messages`, opcional, é o contexto:
tabelas, índices, volume ou exemplos. O pedido vai com `reasoning_effort="high"`; se a sua IA não
tem essa opção, ignore-a em `**options`.

O segundo argumento de `review` é o nome do modelo; `None` usa o padrão do cliente. Entrada vazia ou
grande demais levanta `ReviewError` já em `build_messages`, antes de qualquer envio. Uma resposta
fora do formato também levanta `ReviewError`; falha de conexão, de chave ou do serviço levanta
`AIError`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O trecho e o contexto
saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.review(client, None, messages)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m regex_sql_review.cli consulta.sql --tipo sql --dialeto PostgreSQL
python -m regex_sql_review.cli - --tipo regex --saida analise.txt --uso < expressao.txt
```

A saída padrão traz a análise e, se houver, a versão sugerida; tokens e erros vão para o stderr. No
app a ferramenta usa o modelo Pro; fora dele vale o padrão do cliente (Flash), que
`--modelo deepseek-v4-pro` troca. Um arquivo existente só é trocado com `--substituir`.
`DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m regex_sql_review.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/regex_sql_review
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
