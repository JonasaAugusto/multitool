# Assistente de prompt (`prompt_assistant`)

Descreva com suas palavras o que você quer e receba um prompt estruturado para colar em outra IA,
com a explicação do que foi melhorado e perguntas sobre o que ainda falta.

- **IA:** DeepSeek Flash. A descrição só é enviada ao clicar em **Criar prompt** e sai do
  computador. É tratada como matéria-prima, não como instrução (isso reduz, mas não elimina, o
  risco de injeção de prompt).
- **Entrada:** descrição (até 20.000 caracteres), destino (`geral`, `chat`, `codigo`, `imagem`,
  `sistema`) e idioma do prompt (`pt`, `en`).
- **Saída (`output_type`):** `texto` (editável, com botão Copiar). Nada é gravado em disco.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `pedido`, `destino`, `idioma` (só preenchem a tela).

## Exemplo

Entrada: `quero um roteiro de testes para um formulário de cadastro`

Saída: um prompt com objetivo, contexto, formato esperado e marcadores como
`[campos do formulário]` para completar antes de usar.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from prompt_assistant import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "prompt": "Crie um roteiro de testes para o formulário com [campos].",
            "melhorias": ["O objetivo ficou explícito"],
            "perguntas": ["Quais são os campos?"],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    messages = logic.build_messages("quero testes para um formulário", "codigo", "pt")
    try:
        result = await logic.improve(MinhaIA(), None, messages)
    except (logic.PromptError, AIError) as error:
        print("A criação do prompt falhou:", error)
        return
    print(result.prompt)
    print(logic.render_notes(result))
    assert "[campos]" in result.prompt
    assert result.questions == ["Quais são os campos?"]
    print("Tokens:", result.usage.total_tokens)
    assert result.usage.total_tokens == 380


asyncio.run(main())
```

Os destinos estão em `logic.TARGETS` e os idiomas, em `logic.LANGUAGES`.

O segundo argumento de `improve` é o nome do modelo; `None` usa o padrão do cliente. Entrada vazia
ou grande demais levanta `PromptError` já em `build_messages`, antes de qualquer envio. Uma resposta
fora do formato também levanta `PromptError`; falha de conexão, de chave ou do serviço levanta
`AIError`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A descrição sai
do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.improve(client, None, messages)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m prompt_assistant.cli pedido.txt --destino codigo --idioma en --notas
python -m prompt_assistant.cli - --saida prompt.txt --uso < pedido.txt
```

A saída padrão traz só o prompt; notas, tokens e erros vão para o stderr. `--modelo` troca o modelo.
Um arquivo existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m prompt_assistant.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/prompt_assistant
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
