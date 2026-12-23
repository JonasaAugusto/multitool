# Gerador de QR Code (`qr_code`)

Gera um QR Code de um link ou texto em PNG ou SVG, totalmente offline.

- **Dependências:** `segno` (BSD), em `requirements.txt`; extra `pip install .[qr_code]`.
- **Entrada:** texto; formato (`png`/`svg`), nível de correção, tamanho e cores.
- **Saída (`output_type`):** `arquivo:png`, `arquivo:svg` (vai para a área temporária; use Salvar).
- **Parâmetros pré-configuráveis:** `texto`, `formato`.

QR de Wi-Fi, vCard e PIX, com geração em lote, fica na ferramenta `qr_batch`.

## Usar em outro projeto

`logic.generate` recebe o texto e devolve os bytes do arquivo. Não usa Qt nem internet.

```python
import tempfile
from pathlib import Path

from qr_code.logic import QrError, generate

with tempfile.TemporaryDirectory() as folder:
    target = Path(folder) / "qr.png"
    target.write_bytes(generate("https://exemplo.com", scale=8, dark="#1a237e"))
    assert target.read_bytes().startswith(b"\x89PNG")
    print("QR Code gerado,", target.stat().st_size, "bytes")

try:
    generate("")
except QrError as error:
    print(error)
```

Opções: `fmt` (`png` ou `svg`), `error` (`l`, `m`, `q`, `h`), `scale` (1 a 50), `border` (0 a 20),
`dark` e `light` (`#RRGGBB`). Entrada inválida levanta `QrError`, com mensagem em português.

Pela linha de comando:

```text
python -m qr_code.cli "https://exemplo.com" --saida qr.png
python -m qr_code.cli "https://exemplo.com" --formato svg > qr.svg
```

`-` no lugar do texto lê da entrada padrão, em UTF-8. Um arquivo existente só é trocado com
`--substituir`. No PowerShell 5, prefira `--saida`, porque `>` altera o conteúdo.

A tela, com os requisitos dela instalados, abre com `python -m qr_code.ui`.
