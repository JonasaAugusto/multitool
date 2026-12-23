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

## Usar em outro projeto

`payloads` monta o conteúdo de cada tipo, `logic.render` desenha o QR Code e `logic.batch` gera o lote.
Tudo devolve texto ou bytes, sem gravar nada, e não usa Qt nem internet.

```python
import io
import tempfile
import zipfile
from pathlib import Path

from qr_batch import logic, payloads

code = payloads.pix("pix@exemplo.com", "Fulano de Tal", "Brasília", amount="10,50")
assert code.startswith("000201") and "540510.50" in code and "Brasilia" in code
assert logic.render(code).startswith(b"\x89PNG")

network = payloads.wifi("Rede Exemplo", "senha-exemplo-123")
assert network == "WIFI:T:WPA;S:Rede Exemplo;P:senha-exemplo-123;;"
assert b"<svg" in logic.render(network, "svg", error="q", scale=4)

with tempfile.TemporaryDirectory() as folder:
    table = Path(folder) / "contatos.csv"
    table.write_text("nome;email\nMaria Exemplo;maria@exemplo.com\nJosé;errado\n", "utf-8")
    result = logic.batch("vcard", logic.read_csv(table, "vcard"))
    assert result.count == 1 and result.errors == ["linha 3: E-mail inválido."]
    with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
        assert archive.namelist() == ["001-Maria Exemplo.png", "relatorio.csv"]

try:
    payloads.pix("11912345678", "Fulano de Tal", "Brasília")
except payloads.PayloadError as error:
    print(error)
```

Dado inválido levanta `PayloadError`. `logic.build(tipo, valores)` monta o conteúdo a partir de um
dicionário com as colunas do CSV, e `logic.template(tipo)` devolve o CSV modelo.

Pela linha de comando:

```text
python -m qr_batch.cli wifi --ssid "Rede Exemplo" --pedir-senha --saida wifi.png
python -m qr_batch.cli vcard --nome "Maria Exemplo" --email maria@exemplo.com --saida maria.svg
python -m qr_batch.cli pix --chave pix@exemplo.com --nome "Fulano de Tal" --cidade Brasilia --formato texto
python -m qr_batch.cli modelo pix --saida dados.csv
python -m qr_batch.cli lote pix dados.csv --saida qrs.zip
python -m qr_batch.cli pix --help
```

`--formato texto` dá o PIX copia e cola. No lote, as linhas com erro são informadas no stderr e no
`relatorio.csv`; o código de saída só é 1, sem gravar o ZIP, se nenhum código foi gerado. Um arquivo
existente só é trocado com `--substituir`; o CSV de origem, nem assim.

A senha do Wi-Fi nunca é aceita como argumento, porque ficaria no histórico do terminal. Use
`--pedir-senha`, que pergunta sem mostrar o que é digitado, ou `--senha-da-entrada`, que a lê da entrada
padrão em UTF-8. Quem lê o QR Code vê a senha: divulgue-o como divulgaria a própria senha.

A tela, com os requisitos dela instalados, abre com `python -m qr_batch.ui`.
