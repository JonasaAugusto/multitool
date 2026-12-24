# Tokens e custo de IA

Conta os tokens de um texto no próprio computador e estima quanto custaria enviá-lo a cada modelo da
DeepSeek, da OpenAI, da Anthropic e do Google. Os custos são sempre em dólar, sem conversão.

## Contagem exata ou estimada

| Modelos | Com o vocabulário baixado | Sem ele |
|---|---|---|
| DeepSeek Flash e V4 Pro | exata (vocabulário DeepSeek V4, 6 MB) | estimativa |
| GPT-4o, GPT-4.1 e GPT-5 | exata (o200k_base, 9 MB) | estimativa |
| GPT-6, Claude e Gemini | estimativa, feita com o o200k_base | estimativa |

A OpenAI ainda não diz qual vocabulário o GPT-6 usa. A Anthropic e o Google não publicam os seus, e a
contagem oficial deles exige enviar o texto; esta ferramenta não faz isso. Sem vocabulário, a
estimativa é o tamanho do texto em bytes dividido por quatro: serve para ter uma ideia, e erra mais
em português e em código.

Número estimado aparece com "cerca de". Mesmo a contagem exata é do texto puro: a chamada à API soma
alguns tokens de formatação. Quebras de linha do Windows são contadas como `\n`.

## Preços

- A tabela que acompanha a ferramenta foi lida nas páginas oficiais em 24/12/2026. Cada preço mostra a
  fonte e a data; depois de 60 dias, aparece "confira na fonte".
- **Modelo sem preço cadastrado aparece como "preço desconhecido", nunca como zero.** O mesmo vale para
  o preço do cache: sem ele, um custo que use o cache não é calculado.
- O DeepSeek cobra mais no pico: das 01:00 às 04:00 e das 06:00 às 10:00 UTC, de segunda a sexta, menos
  feriados chineses. A tela mostra os dois custos. Alguns modelos cobram mais acima de certo tamanho
  de entrada; a faixa usada é informada.
- **Editar:** selecione o modelo e clique em "Editar preço…". O valor passa a constar como informado por
  você. "Restaurar preço original" desfaz.
- **Atualizar:** o botão baixa cerca de 7 MB de `https://models.dev/api.json`, que **não é a página
  oficial dos provedores**, mostra as mudanças e só as aplica com outro clique. O que você editou fica.
  Só o preço que mudou e o modelo novo passam a "models.dev, não oficial"; valor igual ao oficial mantém
  a fonte e a data oficiais. O preço de pico não consta na lista.

Não entram na conta: descontos de lote, modos rápidos, cache de duração maior, imagem e áudio.

## Privacidade

O texto não é enviado, salvo nem registrado. A internet só é usada quando você manda baixar um
vocabulário (huggingface.co) ou atualizar os preços (models.dev), e esses pedidos não levam nada seu.
Só os preços alterados são guardados.

## Linha de comando

```text
python -m tokens_custo.cli contar texto.txt --modelo gpt-4o --saida-tokens 500
python -m tokens_custo.cli contar - --json < texto.txt
python -m tokens_custo.cli modelos
python -m tokens_custo.cli baixar-vocabulario deepseek
python -m tokens_custo.cli atualizar-precos --precos precos.json
python -m tokens_custo.cli atualizar-precos --precos precos.json --confirmar
```

Sem `--modelo`, `contar` usa todos. `--precos` aponta o JSON com os preços alterados e vale também em
`contar` e `modelos`; sem `--confirmar`, `atualizar-precos` só mostra o que mudaria. `--modelos-dir`
troca a pasta dos vocabulários. Modelo sem preço gera um aviso, e o código de saída continua 0.

## Limites

- Texto de até 5 milhões de caracteres, em UTF-8. Acima de 100 mil, o texto colado não é mostrado na
  tela, só contado.
- A primeira contagem depois de abrir carrega os vocabulários, e a tela pode parar por até um segundo.
- Os dois vocabulários carregados ocupam cerca de 80 MB de memória.

## Dependências e licenças

`tokenizers` conta e `httpx` baixa. Os vocabulários são MIT e não acompanham o código; o o200k_base é uma
conversão feita por terceiro, conferida contra o original. Detalhes em `LICENCAS.md`.

## Usar em outro projeto

```python
from datetime import date
from decimal import Decimal

from tokens_custo import logic
from tokens_custo.prices import Price, PriceTable, Usage, estimate_cost

# Sem a pasta dos vocabulários, a contagem é uma estimativa, e diz isso.
count = logic.count("Olá, mundo", "exemplo/modelo", None)
assert count.tokens == 3 and not count.exact

price = Price(
    model="exemplo/modelo",
    label="Modelo de exemplo",
    band="padrao",
    above=0,
    input=Decimal("2"),
    output=Decimal("10"),
    cache_read=None,
    cache_write=None,
    source="contrato",
    checked=date.today(),
    origin="editado",
)
table = PriceTable.load().edited(price)
(cost,) = estimate_cost(table, "exemplo/modelo", Usage(count.tokens, output=100))
assert cost.total == Decimal("0.001006")  # dólares
assert estimate_cost(table, "outro/modelo", Usage(count.tokens)) == []  # desconhecido, não zero
```

Para guardar as edições, salve `table.to_dict()` e devolva-o a `PriceTable.load`.
