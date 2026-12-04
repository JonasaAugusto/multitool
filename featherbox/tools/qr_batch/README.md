# QR de Wi-Fi, vCard e PIX (`qr_batch`)

Gera QR Codes de rede Wi-Fi, contato e PIX, um a um ou em lote por CSV, totalmente offline.

## Tipos

- **Wi-Fi:** `WIFI:T:...;S:...;P:...;;` com WPA/WEP/aberta e rede oculta.
- **vCard 3.0:** nome, telefone, e-mail, empresa, cargo, site, endereço e observação.
- **PIX (BR Code estático):** campos EMV com CRC16/CCITT-FALSE. Chaves CPF, CNPJ (inclusive
  alfanumérico), telefone, e-mail ou aleatória, com dígitos verificadores conferidos. Nome e
  cidade perdem acentos e são cortados em 25 e 15 caracteres. Valor, identificador (txid) e
  descrição são opcionais. 11 dígitos que possam ser CPF ou celular exigem a escolha do tipo.

O app não consulta o Banco Central: **antes de divulgar um PIX, leia o código no app do banco e
confira recebedor e valor.** Não gera PIX dinâmico (com cobrança no banco).

## Lote por CSV

Use "Gerar CSV modelo". Separador `;`, `,` ou tabulação; UTF-8 ou Windows-1252; até 1000 linhas.

| Tipo | Colunas (obrigatórias em negrito) |
|---|---|
| wifi | **ssid**, senha, seguranca, oculta, arquivo |
| vcard | **nome**, telefone, email, empresa, cargo, site, endereco, nota, arquivo |
| pix | **chave**, **nome**, **cidade**, tipo_chave, valor, txid, descricao, arquivo |

O resultado é um ZIP com um código por linha e `relatorio.csv` (erros por linha e, no PIX, o
"copia e cola"). Linhas com erro não interrompem o lote. O relatório não inclui senhas de Wi-Fi.

## Entrada e saída

- **Saída (`output_type`):** `arquivo:png`, `arquivo:svg`, `arquivo:zip`, `arquivo:csv` (modelo) e
  `texto` (PIX copia e cola). Arquivos vão para a área temporária; use Salvar.
- **Parâmetros pré-configuráveis:** `tipo`, `valor`.
- Nada digitado é guardado pelo app além dos arquivos gerados.
- **Dependências:** `segno` (BSD), em `requirements.txt`; extra `pip install .[qr_batch]`.
- **Reuso fora do app:**

```python
from featherbox.tools.qr_batch import payloads

payloads.pix("pix@exemplo.com", "Fulano de Tal", "Brasilia", amount="10,50")
```
