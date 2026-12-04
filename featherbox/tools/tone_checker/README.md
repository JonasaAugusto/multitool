# Verificador de tom (`tone_checker`)

Diz se uma mensagem soa adequada, agressiva ou confusa, aponta os trechos e, se pedido, reescreve
mantendo a forma como você escreve. O resultado vai para uma caixa editável.

- **Dependências:** nenhuma além do núcleo (sem `requirements.txt`).
- **Entrada:** mensagem, contexto (opcional) e amostras do seu estilo (opcional).
- **Saída (`output_type`):** `texto` (análise e texto editável)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `texto`, `contexto`. Preencher parâmetros nunca envia nada.
- **Privacidade:** mensagem e contexto só são enviados por clique; as amostras de estilo vão apenas
  em “Reescrever” e só são guardadas (cifradas, entram no backup) em “Salvar meu estilo”. “Esquecer”
  apaga. O conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas não
  elimina, o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 8.000 caracteres de mensagem e 8.000 de amostras.

## Reuso fora do app

`logic.py` não usa Qt; recebe um `DeepSeekClient` e o nome do modelo:

```python
request = logic.prepare("Cadê o relatório?", rewrite=True, style="Oi! Tudo bem?")
result = await logic.review(client, model, request)
```

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/tone_checker
```

Usam um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
