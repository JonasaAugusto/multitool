# Explicador de código legado (`code_explainer`)

Explica um código confuso ou sem comentários linha a linha, com resumo e alertas, e responde perguntas
sobre ele. As linhas mostradas são sempre as originais, e o código nunca é executado.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** código colado, linguagem (opcional) e perguntas (opcional).
- **Saída (`output_type`):** `texto` (relatório copiável)
- **IA:** DeepSeek, modelo Pro (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `codigo`, `linguagem`. Preencher parâmetros nunca envia nada.
- **Privacidade:** o texto exato aparece numa prévia e só sai ao clicar em “Enviar agora”. Senhas,
  chaves e tokens reconhecidos viram marcadores e voltam ao lugar na resposta; e-mail, CPF e telefone
  também, se a opção estiver marcada. Senha de formato desconhecido, nomes e endereços escapam: leia a
  prévia. Nada é guardado. Comentários e textos do código vão isolados como dado (isso reduz, mas não
  elimina, o risco de injeção de prompt).
- **Limites:** 1.000 linhas e 100.000 caracteres; perguntas de até 2.000 caracteres.

## Como funciona

- **Blocos:** cada pedido leva até 150 linhas ou 15.000 caracteres, cortados num começo de função ou
  linha vazia quando há um por perto, com a numeração do código inteiro. Linha maior que isso vai
  sozinha. Cada bloco leva também as linhas que abrem funções nos outros, até 1.000 caracteres.
- **O que falta é dito:** bloco que falhou ou teve a resposta cortada não derruba os outros. As linhas
  sem explicação são listadas, e “Explicar as linhas que faltaram” pede só essas.
- **O que é conferido:** os números de linha citados e, nas perguntas, os trechos copiados. O que não está
  no código aparece como “não conferido”. Achar a linha não prova que a explicação está certa.
- **Perguntas:** cada uma reenvia o código inteiro, o resumo e as 10 últimas perguntas; a prévia diz
  quanto vai e o custo estimado da entrada. Mudar o código começa outra conversa.
- **Esforço alto:** a resposta demora mais e gasta mais tokens de saída, que são cobrados.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from code_explainer import logic
from featherbox_kit.ai import AIError, ChatResult, Usage


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "resumo": "Filtra os itens vazios.",
            "linhas": [{"inicio": 1, "fim": 1, "explicacao": "Guarda só os itens com valor."}],
            "alertas": ["O zero também é descartado."],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    request = logic.prepare("x = [i for i in a if i]", "Python")
    try:
        result = await logic.explain(MinhaIA(), None, request)
    except AIError as error:
        print("A explicação falhou:", error)
        return
    print(result.summary)
    for note in result.notes:
        print(f"linhas {note.start} a {note.end}: {note.text}")
    print("Tokens:", result.usage.total_tokens)
    assert result.notes[0].text == "Guarda só os itens com valor."
    assert result.missing == []  # linhas que a IA deixou sem explicação


asyncio.run(main())
```

`logic.render(result)` monta o relatório completo em texto, com o código original.

- `request.sending()` descreve o que `explain` vai enviar, para mostrar antes; as mensagens são as mesmas.
- `result.problems` traz, em frases, o que faltou ou não confere; `result.failed`, os blocos sem resposta.
- `logic.prepare(code, only=result.missing)` pede só o que faltou, e `logic.merge(result, novo)` junta.

Para perguntar:

```text
thread = followup.Thread(code, "Python", result.summary)
question = thread.prepare("E se a lista vier vazia?")   # question.sending() é a prévia
answer = await followup.ask(client, None, question)
print(followup.render(question, answer))
thread.remember(question.text, answer)                  # vai junto na próxima
```

O segundo argumento de `explain` é o nome do modelo; `None` usa o padrão do cliente. Trecho vazio ou
grande demais levanta `InputError`, antes de qualquer envio.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O código sai do
computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.explain(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m code_explainer.cli rotina.sql --linguagem SQL --uso
python -m code_explainer.cli - --saida explicacao.txt --sim < rotina.sql
python -m code_explainer.cli rotina.sql --ver-envio
python -m code_explainer.cli rotina.sql --pergunta "Quando o saldo fica negativo?"
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

`--ver-envio` mostra o que sairia, sem enviar nem pedir chave; só os códigos dos marcadores, sorteados,
mudam no envio seguinte. Com blocos sem resposta, o relatório sai assim mesmo e o código de saída é 1.

A saída padrão traz só o relatório; avisos, tokens e erros vão para o stderr. Um arquivo existente só
é trocado com `--substituir`. No app a ferramenta usa o modelo Pro; fora dele vale o padrão do
cliente (Flash), que `--modelo deepseek-v4-pro` troca. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m code_explainer.ui`. Ela mostra os
tokens usados e permite cancelar; cancelar não desfaz o envio.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/code_explainer
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
