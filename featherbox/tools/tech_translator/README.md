# Tradutor técnico PT↔EN (`tech_translator`)

Traduz entre português e inglês mantendo o contexto técnico: código, comandos, identificadores e
termos consagrados (deploy, commit, cache) não são traduzidos.

- **IA:** DeepSeek Flash. O texto só é enviado ao clicar em **Traduzir** e sai do computador. É
  tratado como dado: ordens escritas nele são traduzidas, não obedecidas (isso reduz, mas não
  elimina, o risco de injeção de prompt).
- **Entrada:** texto (até 30.000 caracteres), sentido (`auto`, `pt-en`, `en-pt`) e contexto ou
  glossário opcional.
- **Saída (`output_type`):** `texto` (editável, com botão Copiar). Nada é gravado em disco.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `texto`, `direcao` (só preenchem a tela).

## Exemplo

Entrada: `Faz o rollback do deploy antes de abrir o pull request.`

Saída esperada (aproximada): `Roll back the deploy before opening the pull request.`

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio

from featherbox_kit.ai import AIError, ChatResult, Usage
from tech_translator import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. A resposta é só o texto traduzido.
        reply = "Roll back the deploy before opening the pull request."
        return ChatResult(reply, usage=Usage(300, 80, 380))


async def main():
    messages = logic.build_messages(
        "Faz o rollback do deploy antes de abrir o pull request.", "pt-en", "fila = queue"
    )
    try:
        result = await logic.translate(MinhaIA(), None, messages)
    except (logic.TranslationError, AIError) as error:
        print("A tradução falhou:", error)
        return
    print(result.text)
    assert result.text.startswith("Roll back") and not result.truncated
    print("Tokens:", result.usage.total_tokens)
    assert result.usage.total_tokens == 380


asyncio.run(main())
```

Os sentidos estão em `logic.DIRECTIONS`; o contexto é opcional e é cortado em 1.000 caracteres.
`result.truncated` indica que a IA parou no meio e a tradução está incompleta.

O segundo argumento de `translate` é o nome do modelo; `None` usa o padrão do cliente. Entrada vazia
ou grande demais levanta `TranslationError` já em `build_messages`, antes de qualquer envio. Uma
resposta vazia também levanta `TranslationError`; falha de conexão, de chave ou do serviço levanta
`AIError`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O texto e o contexto saem
do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.translate(client, None, messages)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m tech_translator.cli LEIAME.md --direcao pt-en --saida README.md
python -m tech_translator.cli - --contexto "fila = queue" --uso < texto.txt
```

A saída padrão traz só a tradução; avisos, tokens e erros vão para o stderr. Se a resposta vier
cortada, o texto parcial é entregue com um aviso. `--modelo` troca o modelo. Um arquivo existente só
é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m tech_translator.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/tech_translator
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
