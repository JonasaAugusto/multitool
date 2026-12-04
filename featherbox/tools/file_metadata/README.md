# Extrator de metadados (`file_metadata`)

Lê metadados sem alterar os arquivos e sem enviar nada para a internet.

- **Fotos/imagens** (JPG, PNG, WEBP, TIFF, GIF, BMP): formato, dimensões, DPI, EXIF, GPS (com
  coordenadas em graus decimais e aviso de privacidade) e textos de PNG.
- **PDF:** páginas, tamanho da primeira página, versão, dicionário de informações e XMP básico.
  PDFs protegidos pedem a senha na própria tela (ela não é gravada).
- **Áudio** (MP3, M4A/MP4, OGG, Opus, FLAC, WAV, WMA, AIFF): duração, taxa de bits, amostragem,
  canais e tags.
- **Dependências:** `Pillow` (MIT-CMU), `pypdf` (BSD-3-Clause) e `tinytag` (MIT), em
  `requirements.txt`; extra `pip install .[file_metadata]`.
- **Saída (`output_type`):** `json` (copiar como texto) e `arquivo:json` (botão "Gerar JSON" e
  depois Salvar).
- **Limitações:** não remove nem edita metadados; blocos binários proprietários (MakerNote) são
  omitidos; o XMP de imagens é apenas sinalizado.
- **Reuso fora do app:**

```python
from featherbox.tools.file_metadata import logic

logic.extract(Path("foto.jpg")).as_dict()
```
