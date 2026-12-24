# Sentimento de reviews (`review_sentiment`)

Classifica comentários colados ou de um CSV e resume pontos positivos e negativos recorrentes. As
contagens e os exemplos são montados localmente a partir dos números de comentário citados pela IA.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** comentários colados, um por linha ou separados por linha vazia, ou um CSV com escolha
  da coluna.
- **Saída (`output_type`):** `texto` (relatório copiável) e `arquivo:csv`.
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `reviews`. Preencher parâmetros nunca envia nada.
- **Limites:** 2.000 comentários por análise e 15.000 caracteres por comentário; CSV de até 5 MB,
  20.000 linhas e 200 colunas. Acima disso, a ferramenta recusa e diz o limite; nunca corta.

## Como funciona

1. **Prévia.** “Revisar envio” mostra o texto exato, o que foi mascarado, quantos pedidos são e o teto
   de custo da entrada. Só “Enviar agora” envia. Do CSV sai apenas a coluna escolhida.
2. **Lotes.** Cada pedido leva até 100 comentários ou 15.000 caracteres, um de cada vez. A numeração
   de cada lote e as contagens são feitas aqui, não pela IA.
3. **Resumo geral, opcional.** Os temas de mesmo nome são somados neste computador, sem IA. Com mais de
   um lote, “Gerar resumo geral com IA” mostra a prévia de um novo pedido pago, só com a contagem e os
   nomes dos temas; ele escreve o resumo e junta os temas que dizem o mesmo. Sem esse clique, só os
   lotes são enviados.
4. **O que faltou.** Comentário sem resposta, com classificação desconhecida ou repetida fica “sem
   classificação” e é listado. Lote que falha vira aviso e não derruba os outros. “Completar os que
   faltam” pede só esses, com nova prévia, e nunca muda o que já chegou.
5. **Cancelar** mantém os lotes que já chegaram. O pedido em andamento pode ser cobrado.

**CSV lido:** UTF-8 ou Windows-1252, separado por ponto e vírgula, vírgula ou tabulação. Aspas que não
fecham são recusadas, porque juntariam comentários. A primeira linha é o cabeçalho, salvo se você
disser que não.

**CSV gerado:** todas as linhas e colunas do original, na mesma ordem e com o mesmo texto, mais
`sentimento` e `temas`. Linha com a célula do comentário vazia não é enviada e sai como “sem
classificação”. Usa ponto e vírgula e UTF-8 com BOM, para abrir no Excel em português. Célula que a
planilha leria como fórmula recebe um apóstrofo na frente, a única mudança no texto; número com sinal
(`-5`) fica como está.

**Privacidade:** nada é guardado. E-mail, CPF, telefone e outros formatos reconhecidos viram marcadores
no envio e voltam no resultado; a caixa da tela libera os dados pessoais, nunca senhas e chaves. Nomes e
endereços não são reconhecidos. Os comentários vão delimitados como dados, não como instrução: isso
reduz, mas não elimina, o risco de um comentário influenciar a IA. A resposta é validada e exibida como
texto puro. Uma classificação errada, mas bem formada, não é detectada.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from review_sentiment import logic, table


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
    print(table.write(report).decode("utf-8-sig"))
    assert report.counts == {"positivo": 1, "neutro": 0, "negativo": 1}
    assert report.negatives[0].name == "Embalagem"
    assert not report.missing


asyncio.run(main())
```

Os comentários são separados como na tela: um por linha ou, se houver linhas vazias, um por bloco.
`logic.split_reviews(texto)` mostra a separação sem enviar nada.

`prepare` aceita um texto ou uma lista de comentários. Texto vazio ou grande demais levanta `InputError`,
antes de qualquer envio. O segundo argumento de `analyze` é o nome do modelo; `None` usa o padrão do
cliente.

- `logic.preview(request)`: o que vai sair, quantos pedidos e os tokens estimados.
- `on_partial=` em `analyze`: recebe o relatório depois de cada lote; guarde-o para não perder o que foi
  pago se a tarefa for cancelada. `on_progress=` recebe o número do pedido e o total.
- `report.missing`: números sem classificação. `logic.complete(report)` monta o pedido só com eles.
- `report.open_summary`: análise em vários lotes ainda sem resumo geral. `logic.summarize(report)` monta
  esse pedido, que também passa por `preview` e `analyze`.
- `logic.to_json(report)` e `logic.from_json(texto)`: gravam e reabrem a análise, com os comentários.
- `report.warnings`: lotes que falharam e o que a IA inventou ou repetiu.

Com um CSV:

```text
source = table.load("avaliacoes.csv").select(1)      # colunas contadas a partir de 0
request = logic.prepare(source.reviews)
report = await logic.analyze(client, None, request)
Path("saida.csv").write_bytes(table.write(report, source))
```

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
python -m review_sentiment.cli - --saida relatorio.txt --sim < comentarios.txt
python -m review_sentiment.cli --csv dados.csv --coluna comentario --formato csv --saida saida.csv
python -m review_sentiment.cli --csv dados.csv --formato json --saida analise.json
python -m review_sentiment.cli --resumir analise.json --ver-envio
python -m review_sentiment.cli --resumir analise.json
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

`--ver-envio` mostra o texto exato e sai sem enviar nem exigir chave. `--completar` pede de novo, uma
única vez, só o que faltou. `--sem-cabecalho` diz que a primeira linha já é comentário, e `--sem-mascara`
libera os dados pessoais. O custo da entrada aparece antes do envio; com outro endereço de API ou modelo
sem preço conhecido, só os tokens. Se faltar classificação, o código de saída é 0, com aviso. Ctrl+C
entrega o que já chegou e sai com 1.

O resumo geral só é pedido com `--resumir`, a partir da análise gravada em `json`, que contém os
comentários. `--ver-envio` mostra antes o texto dele; só os códigos sorteados dos marcadores mudam de uma
execução para outra. Com `--formato csv`, esse resultado traz só id, comentário, sentimento e temas.

A saída padrão traz só o resultado; avisos, tokens e erros vão para o stderr. Um arquivo existente só
é trocado com `--substituir`. `--modelo` troca o modelo e
`DEEPSEEK_BASE_URL`, o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m review_sentiment.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/review_sentiment
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
