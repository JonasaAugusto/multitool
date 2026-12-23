# Verificador de tom (`tone_checker`)

Diz se uma mensagem soa adequada, agressiva ou confusa, aponta os trechos e, se pedido, reescreve
mantendo a forma como você escreve. O resultado vai para uma caixa editável.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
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

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from tone_checker import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "tom": "agressivo",
            "explicacao": "Soa como cobrança.",
            "pontos": [{"trecho": "Cadê", "problema": "é seco", "sugestao": "peça com gentileza"}],
            "reescrita": "Oi! Consegue me mandar o relatório?",
        }
        return ChatResult(json.dumps(reply), usage=Usage(200, 60, 260))


async def main():
    request = logic.prepare(
        "Cadê o relatório?", context="colega de equipe", style="Oi! Tudo bem?", rewrite=True
    )
    try:
        result = await logic.review(MinhaIA(), None, request)
    except AIError as error:
        print("A análise falhou:", error)
        return
    print(logic.TONES[result.tone])
    print(logic.render_analysis(result))
    print(result.text)
    assert result.tone == "agressivo" and result.rewritten
    assert result.text == "Oi! Consegue me mandar o relatório?"
    assert result.usage.total_tokens == 260


asyncio.run(main())
```

Sem `rewrite=True`, a IA só analisa, o estilo não entra no pedido e `result.text` é a mensagem
original. Entrada vazia ou grande demais levanta `InputError` já em `prepare`, antes de qualquer
envio. Falha de conexão, de chave ou resposta fora do formato levanta `AIError`. O segundo argumento
de `review` é o nome do modelo; `None` usa o padrão do cliente.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A mensagem, o contexto e,
na reescrita, o estilo saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.review(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m tone_checker.cli mensagem.txt --contexto "cliente antigo"
python -m tone_checker.cli - --reescrever --estilo meus-emails.txt --uso < mensagem.txt
```

A saída padrão traz o tom, a análise e, com `--reescrever`, a nova versão; tokens e erros vão para o
stderr. O estilo é lido do arquivo a cada vez e nunca é guardado. `--saida` grava em arquivo, e um
existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m tone_checker.ui`, e o estilo salvo
some ao fechar. Para guardá-lo, use `python -m tone_checker.ui --dados tom.json`. **Esse arquivo não
é cifrado**, ao contrário do que acontece no Featherbox.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/tone_checker
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
