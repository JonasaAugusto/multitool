# Dados fake via chat (`fake_data`)

Janela de conversa em que você descreve um cenário e recebe dados **fictícios**. A DeepSeek desenha
só o **esquema** (campos, tipos e quantidade); as linhas são geradas no seu computador. Por isso a
quantidade entregue é a pedida, e repetir com a mesma semente dá o mesmo resultado.

- **O que vai à IA**, só ao clicar em **Enviar agora**, depois de **Revisar pedido** mostrar o texto
  exato: a sua mensagem, com e-mails, documentos, telefones e senhas reconhecidos trocados por
  marcadores. Nomes e endereços não são reconhecidos. Nos ajustes ("adicione a coluna
  cidade") vão também o primeiro pedido e o esquema atual: nomes e tipos dos campos, limites e
  opções. **Os registros nunca são enviados.** Um nome de pessoa usado como nome de coluna vai.
- **Entrada:** descrição em texto (até 8.000 caracteres), quantidade e semente. A quantidade digitada
  vale mais que a do texto; em branco, vale a que a IA entender.
- **Esquema:** aparece na tela e pode ser salvo e aberto (até 1 MB). Abrir gera os mesmos dados, com a
  quantidade e a semente do arquivo, sem IA, chave nem internet. Se um ajuste manteve valores que o
  esquema sozinho não repete, a tela avisa.
- **Saída (`output_type`):** `json`, `arquivo:json`, `arquivo:csv` (área temporária; use Salvar). A
  tabela mostra os 50 primeiros registros; o arquivo leva todos.
- **CSV:** UTF-8 com BOM, separado por vírgula; textos que pareçam fórmula recebem um apóstrofo.
- **Persistência:** a conversa fica só na memória.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `cenario`, `quantidade`, `formato` (só preenchem a tela).

## Limites

10.000 registros por vez, 60 campos (com os aninhados), 3 níveis de objetos e listas e 500 mil
valores no total. Passar de um limite é erro, nunca um resultado menor. O que a IA não conseguiu
representar, opções desconhecidas, registros ou colunas que saíram e colunas com valores novos
aparecem como aviso.

A quantidade vem do que a IA entendeu do pedido. Se o pedido traz números e nenhum é essa
quantidade, há um aviso; número por extenso não é conferido. O campo **Quantidade** e `--quantidade`
não dependem da IA.

**Gerar de novo** não usa a IA. Com o mesmo esquema e a mesma semente, pedir mais registros mantém as
primeiras linhas e acrescenta outras no fim. A exceção é um campo `unico` sem valores diferentes que
cheguem: é erro, e o conjunto atual fica como está. Valores mantidos em um ajuste vêm do conjunto
anterior, e não da semente: gerar de novo pode trocá-los.

## Tipos do esquema

| Tipo | Opções | Resultado |
|---|---|---|
| `sequencia` | `minimo` (primeiro número) | 1, 2, 3… |
| `inteiro`, `decimal` | `minimo`, `maximo`, `casas` (só decimal) | 0 a 1.000 se não houver limites |
| `booleano` | | `true` ou `false` |
| `opcao` | `opcoes`: valores ou `{"valor", "peso"}` | um deles |
| `texto` | `minimo`, `maximo`, em palavras | palavras soltas |
| `nome`, `empresa`, `endereco` | | inventados, a partir de listas |
| `email`, `url` | | só `example.com`, `example.org` e `example.net` |
| `telefone` | | DDD 00, que não existe |
| `cpf`, `cnpj` | | formato certo, dígitos verificadores **errados** de propósito |
| `cep` | | `00000-xxx` (só 1.000 diferentes) |
| `cidade`, `uf` | | cidades brasileiras; as duas combinam na mesma linha |
| `data`, `data_hora` | `inicio`, `fim` | de 2020 a 2025 se não houver limites |
| `uuid` | | versão 4 |
| `modelo` | `modelo`: `"CLI-{id}"` | troca literal de `{campo}`, sem formatação nem cálculo |
| `objeto` | `campos` | objeto aninhado |
| `lista` | `minimo`, `maximo`, `campos` | lista; com um só campo de `nome` vazio, valores simples |

Todos aceitam `nulos` (porcentagem de vazios) e `manter` (copia o valor do conjunto anterior, linha
por linha). `unico` impede repetição, menos em `booleano`, `objeto` e `lista`; se não houver valores
diferentes que cheguem, é erro.

Domínio de e-mail ou link que não seja reservado para exemplos vira `example.com`, também dentro de
`opcao` e `modelo`. Texto fixo que parece telefone ou documento só gera aviso, e um número montado
por `modelo` não é conferido. Nomes podem coincidir com os de alguém. Campos como preço e total não
fecham entre si, e um sistema que confere CPF recusa os daqui.

## Exemplo

Entrada: `3 produtos fictícios com nome e preço`

```json
[{"nome": "Caneca", "preco": 39.9}, {"nome": "Caderno", "preco": 12.5}, {"nome": "Caneca", "preco": 27.0}]
```

## Usar em outro projeto

A lógica não usa Qt. Com um esquema pronto, não precisa de IA, chave nem rede:

```python
from fake_data import logic
from fake_data.schema import parse_schema

schema = parse_schema(
    {
        "quantidade": 1000,
        "campos": [
            {"nome": "id", "tipo": "sequencia"},
            {"nome": "nome", "tipo": "nome"},
            {"nome": "email", "tipo": "email", "unico": True},
            {"nome": "plano", "tipo": "opcao", "opcoes": ["grátis", "pago"]},
        ],
    }
)
reply = logic.regenerate(schema, seed=42)
print(logic.to_json(reply.records[:2]))
assert len(reply.records) == 1000 and reply.records[-1]["id"] == 1000
assert len({record["email"] for record in reply.records}) == 1000
assert logic.regenerate(schema, seed=42).records == reply.records
```

`logic.export(registros, "json" | "csv")` devolve os bytes do arquivo. `dump_schema(schema, seed)` e
`load_schema(texto)` gravam e leem o esquema com a semente. Mudar as listas de nomes, ruas ou
cidades de `generator.py` muda o resultado das sementes.

Para a IA desenhar o esquema, passe qualquer objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`; aqui, a DeepSeek, cujo cliente acompanha o kit. O pedido sai do
computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
conversation = logic.Conversation()
for prompt in ("1000 clientes com nome e e-mail", "adicione a cidade"):
    request = logic.build_request(prompt, conversation)
    reply = await logic.generate(client, None, request, conversation)
    conversation.remember(prompt, reply)
```

`request.messages` são as mensagens exatas do pedido. E-mail, CPF, CNPJ, telefone, CEP, cartão, chave
Pix, senhas e chaves reconhecidos vão como marcadores (`[[EMAIL-1a2b-1]]`), e os valores voltam na
resposta. `build_request(..., personal=False)` libera os dados pessoais, nunca as senhas e chaves.
Nomes e endereços não são reconhecidos: mostre as mensagens antes de enviar.

O segundo argumento de `generate` é o modelo; `None` usa o padrão do cliente. `count` vence a
quantidade da IA, e `seed` fixa a semente. `reply.warnings` traz os avisos, e `reply.schema` e
`reply.seed`, o que é preciso para repetir. `Conversation` guarda o primeiro pedido e o último
conjunto; sem `remember`, cada pedido começa do zero.

Pedido vazio ou grande demais levanta `FakeDataError` já em `build_request`, antes do envio. Esquema
inválido e resposta com registros prontos levantam `ReplyError`, que também é `FakeDataError`;
resposta cortada, JSON inválido e falha de conexão, de chave ou do serviço levantam `AIError`. As
respostas recusadas trazem em `usage` os tokens cobrados.

## Linha de comando

Com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m fake_data.cli "clientes com nome e cidade" --quantidade 1000 --semente 7 --saida clientes.json --salvar-esquema esquema.json
python -m fake_data.cli "adicione a coluna idade" --anterior clientes.json --formato csv --uso
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

`--ver-envio` mostra o texto exato que sairia, já mascarado, e termina sem enviar nem exigir chave.
`--sem-mascara` manda os dados pessoais como estão; senhas e chaves continuam mascaradas.

Sem IA, sem chave e sem rede, a partir do esquema salvo:

```text
python -m fake_data.cli --esquema esquema.json --saida clientes-de-novo.json
```

A mensagem da IA, a semente usada, os avisos, os tokens e os erros vão para o stderr. `--anterior` lê
um conjunto em JSON para o pedido ajustar: os valores das colunas que não mudam são copiados aqui, e
só os nomes e tipos dos campos são enviados. O esquema de um ajuste não contém os valores copiados;
para repetir, use `--esquema` junto com o mesmo `--anterior`.

`--saida` e `--salvar-esquema` não podem ser um arquivo de entrada, nem com `--substituir`: nada é
enviado nem gravado, e o código de saída é 1. Sem registros, nada é gerado e o código também é 1;
uso errado é 2. Um arquivo existente só é trocado com `--substituir`. `--modelo` troca o modelo, e
`DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m fake_data.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/fake_data
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
