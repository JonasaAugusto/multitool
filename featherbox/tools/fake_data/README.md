# Dados fake via chat (`fake_data`)

Janela de conversa em que você descreve um cenário e a DeepSeek devolve dados **fictícios** em
JSON. Dá para pedir ajustes ("adicione a coluna cidade") e exportar o último conjunto.

- **IA:** DeepSeek Flash. O texto só é enviado ao clicar em **Enviar** e sai do computador. Nos
  ajustes vão junto o primeiro pedido e o último conjunto gerado (conjuntos muito grandes são
  enviados parcialmente).
- **Entrada:** descrição em texto (até 8.000 caracteres).
- **Saída (`output_type`):** `json`, `arquivo:json`, `arquivo:csv` (área temporária; use Salvar).
- **Limites:** o modelo é instruído a gerar no máximo 100 registros; a tela aceita até 500.
- **CSV:** UTF-8 com BOM, separado por vírgula; textos que pareçam fórmula recebem um apóstrofo.
- **Persistência:** a conversa fica só na memória.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `cenario`, `formato` (só preenchem a tela).

Os dados são inventados por IA: não presuma consistência de somas, dígitos verificadores etc.

## Exemplo

Entrada: `3 produtos fictícios com nome e preço`

```json
[{"nome": "Caneca Aurora", "preco": 39.9}]
```

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from fake_data import logic
from featherbox_kit.ai import AIError, ChatResult, Usage


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        product = {"nome": "Caneca Aurora", "preco": 39.9}
        if len(messages) > 2:  # um ajuste leva junto o conjunto anterior
            product["cor"] = "azul"
        reply = {"mensagem": "Um produto fictício.", "registros": [product]}
        return ChatResult(json.dumps(reply), usage=Usage(300, 40, 340))


async def main():
    conversation = logic.Conversation()
    try:
        for prompt in ("1 produto com nome e preço", "adicione a cor"):
            messages = logic.build_messages(prompt, conversation)
            reply = await logic.generate(MinhaIA(), None, messages)
            conversation.remember(prompt, reply)
    except (logic.FakeDataError, AIError) as error:
        print("A geração falhou:", error)
        return
    print(logic.to_json(conversation.records))
    assert conversation.records == [{"nome": "Caneca Aurora", "preco": 39.9, "cor": "azul"}]
    assert logic.export(conversation.records, "csv").endswith(b"Caneca Aurora,39.9,azul\r\n")
    assert reply.usage.total_tokens == 340


asyncio.run(main())
```

`Conversation` guarda o primeiro pedido e o último conjunto; sem `remember`, cada pedido começa do
zero. `logic.export(registros, "json" | "csv")` devolve os bytes do arquivo.

O segundo argumento de `generate` é o nome do modelo; `None` usa o padrão do cliente. Pedido vazio ou
grande demais levanta `FakeDataError` já em `build_messages`, antes de qualquer envio. Resposta fora
do formato ou cortada também levanta `FakeDataError`; JSON inválido e falha de conexão, de chave ou
do serviço levantam `AIError`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O pedido e os dados já
gerados saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
reply = await logic.generate(client, None, messages)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m fake_data.cli "20 clientes com nome e cidade" --saida clientes.json
python -m fake_data.cli "adicione a coluna idade" --anterior clientes.json --formato csv --uso
```

A saída é igual à do arquivo gerado na tela; a mensagem da IA, os tokens e os erros vão para o
stderr. `--anterior` lê um conjunto em JSON e o envia junto, para o pedido ajustá-lo; como na tela,
um conjunto muito grande segue só em parte, e o resultado pode vir incompleto. Por isso `--saida` não
pode ser o próprio arquivo de `--anterior`, nem com `--substituir`: nada é enviado nem gravado, e o
código de saída é 1. Sem registros, nada é gerado e o código também é 1. `--modelo` troca o modelo.
Um arquivo existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m fake_data.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/fake_data
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
