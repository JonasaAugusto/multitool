# Gerador de QR Code (`qr_code`)

Gera um QR Code de um link ou texto em PNG ou SVG, totalmente offline.

- **Dependências:** `segno` (BSD), em `requirements.txt`; extra `pip install .[qr_code]`.
- **Entrada:** texto; formato (`png`/`svg`), nível de correção, tamanho e cores.
- **Saída (`output_type`):** `arquivo:png`, `arquivo:svg` (vai para a área temporária; use Salvar).
- **Parâmetros pré-configuráveis:** `texto`, `formato`.
- **Reuso fora do app:** `logic.generate("https://exemplo.com", fmt="svg") -> bytes` não usa Qt.

QR de Wi-Fi, vCard e PIX, com geração em lote, fica na ferramenta `qr_batch`.
