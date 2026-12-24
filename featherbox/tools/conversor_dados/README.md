# Conversor de dados (`conversor_dados`)

Converte entre **JSON, YAML, TOML, CSV e XML**, em qualquer direção e sem internet. Antes de salvar,
mostra o que muda. É outra ferramenta, e não o `conversor`, que trata de mídia e documentos.

- **Perda:** a informação deixa de existir, e converter de volta não a recupera. Exemplo: o
  comentário de um YAML. Nada pode ser salvo ou copiado sem o seu aceite.
- **Aviso:** só a forma mudou, e o dado continua lá. Exemplo: o número 10 virar o texto "10" no CSV.

Cada linha diz onde foi: `[0].idade` é o campo `idade` do primeiro item da lista, porque a contagem
começa em zero. O arquivo original nunca é alterado.

## Por que um JSON qualquer não vira CSV

CSV é uma tabela: só linhas e colunas. Uma lista em que cada item tem os mesmos campos cabe nela:

```json
[{"nome": "Ana", "idade": 30}, {"nome": "Bia", "idade": 25}]
```

```text
nome,idade
Ana,30
Bia,25
```

Já este JSON não é uma lista de coisas parecidas. Qual seria a linha: a loja, o dono ou cada dia?

```json
{"loja": "Sol", "dono": {"nome": "Ana"}, "dias": ["seg", "ter"]}
```

Qualquer escolha seria um palpite, então a ferramenta recusa e explica. Para esse caso, use YAML, TOML
ou XML, ou converta só a parte do arquivo que é uma lista. Um objeto que só contém uma lista, como
`{"clientes": [...]}`, é aceito; o nome `clientes` se perde, e isso é avisado.

## O que cada destino não comporta

| Destino | Perde (pede aceite) | Muda só a forma (avisa) |
|---|---|---|
| todos | comentários; valores antigos de chave repetida, se você aceitar repetidas | âncoras e referências do YAML viram cópias |
| JSON | `NaN` e infinito viram nulo | datas viram texto |
| YAML | nada além do que vale para todos | horas sem data viram texto |
| TOML | nulos ficam de fora ou viram texto vazio; segundos com mais de 6 casas são cortados | a ordem das chaves pode mudar; uma lista solta vai para a chave `itens` |
| CSV | nulo e texto vazio ficam iguais; datas e `NaN` viram texto; o nome da lista | números e verdadeiro/falso viram texto; lista dentro de célula vira JSON |
| XML | nulo, lista vazia e objeto vazio viram elemento vazio; lista de um item vira elemento único; datas e `NaN` viram texto | números e verdadeiro/falso viram texto; nomes inválidos viram `campo` |

**Nulo em lista** não pode ficar de fora no TOML, porque mudaria a posição dos outros. A conversão é
recusada, a menos que você escolha texto vazio.

**Fórmulas em CSV:** uma célula que começa com `=`, `+`, `-` ou `@` pode ser executada pelo Excel ou por
outra planilha. O dado não é alterado, mas há um aviso. Não abra na planilha dados de quem você não
conhece sem conferir essas células.

## Como cada formato é lido

- **YAML sem aspas:** vale a versão 1.2. `no`, `yes`, `on` e `0123` são texto, e não falso ou número.
  Programas antigos podem ler outra coisa, e por isso há um aviso.
- **XML:** atributo vira a chave `@nome`; texto ao lado de atributos ou de outros elementos vira
  `#text`; elementos repetidos viram lista. `<p id="1">oi</p>` é `{"p": {"@id": "1", "#text": "oi"}}`.
  A ordem entre textos e elementos misturados não se mantém, e isso aparece como perda.
- **CSV e XML** só têm texto. Com "Reconhecer números", `10` vira número, mas `0123` continua texto.
- **Números** mantêm todos os dígitos, mesmo os que o JavaScript ou o Excel arredondariam.

## Conferência automática

Antes de entregar, a ferramenta lê o próprio resultado e o compara, valor por valor, com o que deveria
estar nele. Se houver diferença que não foi avisada, nada é gerado.

## Limites e segurança

- Entrada de até 5 MB, 200 mil valores e 100 níveis; resultado de até 20 MB. Texto em UTF-8 ou UTF-16; o
  XML pode declarar outra codificação.
- Um arquivo no limite pode levar perto de 20 segundos. A tela não trava, e **Cancelar** encerra o
  trabalho.
- XML com `DOCTYPE`, YAML que cria objetos e referências que se multiplicam são recusados.
- Nada é enviado nem registrado. A cópia temporária só existe durante o salvamento.
- Na tela, as caixas mostram até 1 milhão de caracteres; o arquivo salvo é sempre completo.

## Usar em outro projeto

```python
from conversor_dados.logic import DataError, convert

original = '{"id": 12345678901234567890, "cep": "01310"}'
yaml = convert(original, "json", "yaml")
back = convert(yaml.text, "yaml", "json")
assert "12345678901234567890" in back.text and '"01310"' in back.text
assert not yaml.has_loss and not back.has_loss

toml = convert('{"nome": "Ana", "apelido": null}', "json", "toml")
for notice in toml.notices:
    print("Perda" if notice.loss else "Aviso", notice.message, notice.path, notice.count)
assert toml.has_loss  # o TOML não tem nulo: decida antes de usar toml.text

try:
    convert('{"loja": "Sol", "dono": {"nome": "Ana"}}', "json", "csv")
except DataError as error:
    print(error)  # não é uma tabela
    refused = True
assert refused
```

`convert` devolve texto e não grava nada. O CSV sai com `\r\n`: grave com `write_bytes(text.encode())`,
para o Windows não trocar as quebras de linha. As opções estão em `ReadOptions` e `WriteOptions`. Para
poder cancelar, use `worker.convert`, que roda em outro processo; o programa precisa da guarda
`if __name__ == "__main__":`.

Pela linha de comando:

```text
python -m conversor_dados.cli converter dados.json --para yaml
python -m conversor_dados.cli converter config.yaml --saida config.toml --aceitar-perdas
python -m conversor_dados.cli converter clientes.csv --para json --reconhecer-tipos --separador ";"
```

Se houver perda, a lista aparece, nada é gerado e o código de saída é 1; repita com `--aceitar-perdas`
se ela não fizer falta. `-` no lugar do arquivo lê da entrada padrão. Um arquivo existente só é trocado
com `--substituir`, e o de entrada nunca.

A tela, com os requisitos dela instalados, abre com `python -m conversor_dados.ui`.
