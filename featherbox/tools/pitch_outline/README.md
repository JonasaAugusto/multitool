# Estrutura de pitch (`pitch_outline`)

Sugere título, gancho, slides com tópicos e dicas, ajustados ao público e à duração. O resultado
é Markdown editável.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** descrição do projeto, público e duração.
- **Saída (`output_type`):** `texto` (Markdown editável e copiável)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `descricao`, `publico`, `minutos`. Preencher parâmetros nunca envia nada.
- **Privacidade:** descrição e público só são enviados ao clicar em “Gerar estrutura”; nada é
  guardado. O conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas
  não elimina, o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 8.000 caracteres de descrição, 1 a 90 minutos, 30 slides.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from pitch_outline import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "titulo": "Caixa de ferramentas",
            "gancho": "Dez aplicativos em um só.",
            "slides": [
                {
                    "titulo": "Problema",
                    "objetivo": "Mostrar a dor",
                    "topicos": ["Muitos aplicativos para tarefas pequenas"],
                }
            ],
            "dicas": ["Mostre uma demonstração"],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    request = logic.prepare("Aplicativo com várias ferramentas", audience="Clientes", minutes=5)
    try:
        outline = await logic.generate(MinhaIA(), None, request)
    except AIError as error:
        print("O roteiro falhou:", error)
        return
    print(logic.to_markdown(outline))
    print("Tokens:", outline.usage.total_tokens)
    assert outline.slides[0].title == "Problema"
    assert "## 1. Problema" in logic.to_markdown(outline)


asyncio.run(main())
```

O segundo argumento de `generate` é o nome do modelo; `None` usa o padrão do cliente. Descrição vazia
ou grande demais e duração fora do limite levantam `InputError`, antes de qualquer envio.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A descrição sai
do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
outline = await logic.generate(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m pitch_outline.cli projeto.md --publico "investidores" --minutos 5 --uso
python -m pitch_outline.cli - --saida roteiro.md < projeto.md
```

A saída padrão traz só o Markdown; avisos, tokens e erros vão para o stderr. Um arquivo existente só
é trocado com `--substituir`. `--modelo` troca o modelo e
`DEEPSEEK_BASE_URL`, o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m pitch_outline.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/pitch_outline
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
