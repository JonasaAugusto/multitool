# Sentimento de reviews (`review_sentiment`)

Classifica um conjunto de comentários e resume pontos positivos e negativos recorrentes. As
contagens e os exemplos são montados localmente a partir dos números de comentário citados pela IA.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** comentários, um por linha ou separados por linha vazia.
- **Saída (`output_type`):** `texto` (relatório copiável)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `reviews`. Preencher parâmetros nunca envia nada.
- **Privacidade:** os comentários só são enviados ao clicar em “Analisar”; nada é guardado. O
  conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas não elimina,
  o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 150 comentários e 20.000 caracteres por lote.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from review_sentiment import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "resumo": "A entrega agrada; a embalagem, não.",
            "classificacao": {"1": "positivo", "2": "negativo"},
            "positivos": [{"tema": "Entrega", "ids": [1]}],
            "negativos": [{"tema": "Embalagem", "ids": [2]}],
            "sugestoes": ["Reforçar a embalagem"],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    request = logic.prepare("Entrega rápida\nA caixa chegou amassada")
    try:
        report = await logic.analyze(MinhaIA(), None, request)
    except AIError as error:
        print("A análise falhou:", error)
        return
    print(logic.render(report))
    print("Tokens:", report.usage.total_tokens)
    assert report.counts == {"positivo": 1, "neutro": 0, "negativo": 1}
    assert report.negatives[0].name == "Embalagem"


asyncio.run(main())
```

Os comentários são separados como na tela: um por linha ou, se houver linhas vazias, um por bloco.
`logic.split_reviews(texto)` mostra a separação sem enviar nada.

O segundo argumento de `analyze` é o nome do modelo; `None` usa o padrão do cliente. Texto vazio ou
grande demais levanta `InputError`, antes de qualquer envio.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. Os comentários
saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
report = await logic.analyze(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m review_sentiment.cli comentarios.txt --uso
python -m review_sentiment.cli - --saida relatorio.txt < comentarios.txt
```

A saída padrão traz só o relatório; avisos, tokens e erros vão para o stderr. Um arquivo existente só
é trocado com `--substituir`. `--modelo` troca o modelo e
`DEEPSEEK_BASE_URL`, o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m review_sentiment.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/review_sentiment
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
