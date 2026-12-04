# Corretor PT-BR (`proofreader`)

Corrige ortografia e gramática ajustando o registro ao objetivo informado (README, mensagem
formal, post ou texto livre) e lista o que mudou.

- **Dependências:** nenhuma além do núcleo (sem `requirements.txt`).
- **Entrada:** texto e objetivo (opcional; sem ele o registro atual é mantido).
- **Saída (`output_type`):** `texto` (texto corrigido editável e lista de mudanças)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `texto`, `objetivo`. Preencher parâmetros nunca envia nada.
- **Privacidade:** texto e objetivo só são enviados ao clicar em “Corrigir”; nada é guardado. O
  conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas não elimina,
  o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 12.000 caracteres por envio.

## Reuso fora do app

`logic.py` não usa Qt; recebe um `DeepSeekClient` e o nome do modelo:

```python
request = logic.prepare("Nos vamos a reunião.", "mensagem formal")
result = await logic.correct(client, model, request)
print(result.text)
```

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/proofreader
```

Usam um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
