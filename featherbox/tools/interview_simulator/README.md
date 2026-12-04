# Simulador de entrevista (`interview_simulator`)

Entrevista em formato de chat sobre qualquer tema (emprego, banca de projeto, idioma…): uma
pergunta por vez, feedback a cada resposta e avaliação final.

- **Dependências:** nenhuma além do núcleo (sem `requirements.txt`).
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

## Reuso fora do app

`logic.py` não usa Qt; recebe um `DeepSeekClient` e o nome do modelo:

```python
interview = logic.Interview("Banca de TCC")
turn = await interview.start(client, model)
turn = await interview.answer(client, model, "Meu trabalho trata de…")
summary = await interview.finish(client, model)
```

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/interview_simulator
```

Usam um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
