# Explicador de código legado (`code_explainer`)

Explica um trecho confuso ou sem comentários linha a linha, com resumo e alertas. As linhas
mostradas são as originais; linhas que a IA deixar de explicar são marcadas.

- **Dependências:** nenhuma além do núcleo (sem `requirements.txt`).
- **Entrada:** código colado e linguagem (opcional).
- **Saída (`output_type`):** `texto` (relatório copiável)
- **IA:** DeepSeek, modelo Pro (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `codigo`, `linguagem`. Preencher parâmetros nunca envia nada.
- **Privacidade:** o código só é enviado ao clicar em “Explicar”; nada é guardado. O conteúdo colado
  é delimitado e tratado como dado, não como instrução (isso reduz, mas não elimina, o risco de
  injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 200 linhas e 20.000 caracteres por envio.

## Reuso fora do app

`logic.py` não usa Qt; recebe um `DeepSeekClient` e o nome do modelo:

```python
request = logic.prepare("x = [i for i in a if i]", "Python")
result = await logic.explain(client, model, request)
print(logic.render(result))
```

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/code_explainer
```

Usam um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
