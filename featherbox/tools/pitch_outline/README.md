# Estrutura de pitch (`pitch_outline`)

Sugere título, gancho, slides com tópicos e dicas, ajustados ao público e à duração. O resultado
é Markdown editável.

- **Dependências:** nenhuma além do núcleo (sem `requirements.txt`).
- **Entrada:** descrição do projeto, público e duração.
- **Saída (`output_type`):** `texto` (Markdown editável e copiável)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `descricao`, `publico`, `minutos`. Preencher parâmetros nunca envia nada.
- **Privacidade:** descrição e público só são enviados ao clicar em “Gerar estrutura”; nada é
  guardado. O conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas
  não elimina, o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 8.000 caracteres de descrição, 1 a 90 minutos, 30 slides.

## Reuso fora do app

`logic.py` não usa Qt; recebe um `DeepSeekClient` e o nome do modelo:

```python
request = logic.prepare("App de ferramentas", audience="Clientes", minutes=5)
outline = await logic.generate(client, model, request)
print(logic.to_markdown(outline))
```

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/pitch_outline
```

Usam um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
