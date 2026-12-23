# Simulador de entrevista (`interview_simulator`)

Entrevista em formato de chat sobre qualquer tema (emprego, banca de projeto, idioma…): uma
pergunta por vez, feedback a cada resposta e avaliação final.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** tema, contexto (opcional) e suas respostas.
- **Saída (`output_type`):** `texto` (conversa copiável)
- **IA:** DeepSeek, modelo Pro (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `tema`, `contexto`. Preencher parâmetros nunca envia nada.
- **Privacidade:** tema, contexto e respostas são enviados ao iniciar, responder ou encerrar. A
  conversa fica só na memória. O conteúdo colado é delimitado e tratado como dado, não como
  instrução (isso reduz, mas não elimina, o risco de injeção de prompt). A resposta é validada e
  exibida como texto puro.
- **Limites:** 4.000 caracteres por resposta e 30 respostas por entrevista.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from interview_simulator import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        if messages[-1]["content"].startswith("Encerramento"):
            reply = {"resumo": "Bom começo.", "pontos_fortes": ["clareza"], "melhorias": []}
        elif len(messages) == 2:
            reply = {"feedback": "", "pergunta": "Qual problema o trabalho resolve?"}
        else:
            reply = {"feedback": "Cite dados.", "pergunta": "Como você mediu o resultado?"}
        return ChatResult(json.dumps(reply), usage=Usage(200, 40, 240))


async def main():
    client = MinhaIA()
    interview = logic.Interview("Banca de TCC", "Trabalho sobre economia de energia")
    try:
        first = await interview.start(client, None)
        turn = await interview.answer(client, None, "Reduz o consumo dos laboratórios.")
        summary = await interview.finish(client, None)
    except (logic.InputError, AIError) as error:
        print("A entrevista parou:", error)
        return
    print(first.question, turn.feedback, turn.question, sep="\n")
    print(logic.render_summary(summary))
    assert turn.feedback == "Cite dados." and interview.finished
    assert summary.strengths == ("clareza",)
    assert summary.usage.total_tokens == 240  # tokens só desta chamada


asyncio.run(main())
```

O segundo argumento de cada chamada é o nome do modelo; `None` usa o padrão do cliente. Tema vazio,
resposta grande demais e chamada fora de hora levantam `InputError`, antes de qualquer envio. Uma
resposta fora do formato levanta `ResponseError`, que é um `AIError`, como as falhas de conexão, de
chave e do serviço. Se uma chamada falha, o histórico não muda: repita-a com a mesma resposta.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O tema, o contexto e as
respostas saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
first = await interview.start(client, "deepseek-v4-pro")
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m interview_simulator.cli "Vaga de suporte" --contexto vaga.txt --modelo deepseek-v4-pro
python -m interview_simulator.cli "Banca de TCC" --saida conversa.txt --uso
```

- Cada linha digitada é uma resposta. `/fim`, ou o fim da entrada, encerra e pede a avaliação; sem
  nenhuma resposta, não há avaliação e o código de saída é 1.
- Se um envio falha, a resposta fica guardada: Enter a envia de novo; outro texto a substitui.
- Com `--saida`, a conversa aparece no stderr e o arquivo é gravado no fim, mesmo se a avaliação
  falhar. Um arquivo existente só é trocado com `--substituir`.
- Sem `--modelo`, vale o padrão do cliente (Flash); o app usa o Pro. A tela avulsa também usa o
  padrão. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m interview_simulator.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/interview_simulator
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
