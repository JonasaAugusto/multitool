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
- **Dependências:** nenhuma além do núcleo.
- **Parâmetros pré-configuráveis:** `cenario`, `formato` (só preenchem a tela).
- **Reuso fora do app:** `logic.build_messages(texto, logic.Conversation())` e
  `await logic.generate(cliente, modelo, mensagens)`, sem Qt.

Os dados são inventados por IA: não presuma consistência de somas, dígitos verificadores etc.

## Exemplo

Entrada: `3 produtos fictícios com nome e preço`

```json
[{"nome": "Caneca Aurora", "preco": 39.9}]
```
