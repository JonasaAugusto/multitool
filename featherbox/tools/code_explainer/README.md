# Explicador de código legado (`code_explainer`)

Explica um trecho confuso ou sem comentários linha a linha, com resumo e alertas. As linhas
mostradas são as originais; linhas que a IA deixar de explicar são marcadas.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** código colado e linguagem (opcional).
- **Saída (`output_type`):** `texto` (relatório copiável)
- **IA:** DeepSeek, modelo Pro (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `codigo`, `linguagem`. Preencher parâmetros nunca envia nada.
- **Privacidade:** o código só é enviado ao clicar em “Explicar”; nada é guardado. O conteúdo colado
  é delimitado e tratado como dado, não como instrução (isso reduz, mas não elimina, o risco de
  injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 200 linhas e 20.000 caracteres por envio.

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
python -m code_explainer.cli - --saida explicacao.txt < rotina.sql
```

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
