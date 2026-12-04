# Sentimento de reviews (`review_sentiment`)

Classifica um conjunto de comentários e resume pontos positivos e negativos recorrentes. As
contagens e os exemplos são montados localmente a partir dos números de comentário citados pela IA.

- **Dependências:** nenhuma além do núcleo (sem `requirements.txt`).
- **Entrada:** comentários, um por linha ou separados por linha vazia.
- **Saída (`output_type`):** `texto` (relatório copiável)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `reviews`. Preencher parâmetros nunca envia nada.
- **Privacidade:** os comentários só são enviados ao clicar em “Analisar”; nada é guardado. O
  conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas não elimina,
  o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 150 comentários e 20.000 caracteres por lote.

## Reuso fora do app

`logic.py` não usa Qt; recebe um `DeepSeekClient` e o nome do modelo:

```python
request = logic.prepare("Ótimo produto" + chr(10) + "Demorou a chegar")
report = await logic.analyze(client, model, request)
print(logic.render(report))
```

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/review_sentiment
```

Usam um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
