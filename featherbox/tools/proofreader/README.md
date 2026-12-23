# Corretor PT-BR (`proofreader`)

Corrige ortografia e gramática ajustando o registro ao objetivo informado (README, mensagem
formal, post ou texto livre) e lista o que mudou.

- **Dependências:** `httpx` (BSD), em `requirements.txt`, usada só pelo cliente da DeepSeek.
- **Entrada:** texto e objetivo (opcional; sem ele o registro atual é mantido).
- **Saída (`output_type`):** `texto` (texto corrigido editável e lista de mudanças)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `texto`, `objetivo`. Preencher parâmetros nunca envia nada.
- **Privacidade:** texto e objetivo só são enviados ao clicar em “Corrigir”; nada é guardado. O
  conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas não elimina,
  o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 12.000 caracteres por envio.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from proofreader.logic import correct, prepare


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "texto_corrigido": "Nós vamos à reunião.",
            "alteracoes": [{"original": "Nos", "correcao": "Nós", "motivo": "acentuação"}],
            "observacoes": [],
        }
        return ChatResult(json.dumps(reply), usage=Usage(120, 40, 160))


async def main():
    request = prepare("Nos vamos a reunião.", "mensagem formal")
    try:
        result = await correct(MinhaIA(), None, request)
    except AIError as error:
        print("A correção falhou:", error)
        return
    print(result.text)
    for change in result.changes:
        print(f"{change.before} -> {change.after} ({change.reason})")
    print("Tokens:", result.usage.total_tokens)
    assert result.text == "Nós vamos à reunião."


asyncio.run(main())
```

O segundo argumento de `correct` é o nome do modelo; `None` usa o padrão do cliente. Texto vazio ou
grande demais levanta `InputError`, antes de qualquer envio.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O texto sai do
computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await correct(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m proofreader.cli texto.md --objetivo "mensagem formal" --mudancas --uso
python -m proofreader.cli - --saida corrigido.md < texto.md
```

A saída padrão traz só o texto corrigido; mudanças, tokens e erros vão para o stderr. Um arquivo
existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m proofreader.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/proofreader
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
