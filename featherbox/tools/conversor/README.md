# Conversor e compactador (`conversor`)

Converte e reduz arquivos no próprio computador. Nada é enviado para a internet.

| Entrada | Converte para |
|---|---|
| mp3, wav, flac, ogg, opus, m4a, aac, wma, aiff, amr | mp3, wav, flac, ogg, opus, m4a, aac |
| mp4, mkv, webm, avi, mov, wmv, flv, m4v, mpg, ts, 3gp | mp4, mkv, webm, mov, avi, gif, ou só o áudio |
| jpg, png, webp, bmp, tiff, gif, ico | jpg, png, webp, tiff, bmp, gif, ico, pdf |
| docx, txt, md | docx, txt, md, pdf |
| pdf | txt, md, docx, png, jpg (páginas) |

**Compactar:** áudio (mp3, opus, ogg, m4a), vídeo (mp4, webm, mkv, mov), imagem (jpg, webp, png com
paleta), PDF (recomprime imagens e remove repetições), DOCX (reduz as imagens) e TXT/MD (zip). Se o
resultado não ficar menor, nada é gerado e a tela explica.

- **Entrada:** um ou vários arquivos. Várias imagens para PDF podem virar um único documento; os
  demais lotes saem num ZIP.
- **Saída (`output_type`):** `arquivo:<formato>` (área temporária; use Salvar).
- **Parâmetros pré-configuráveis** (busca inteligente): `origem` (tipo ou extensão; aceita "foto",
  "áudio"...), `destino`, `modo` (`converter`/`compactar`), `qualidade`. Exemplos:
  `{"origem": "imagem", "destino": "pdf"}`, `{"origem": "mp4", "destino": "mp3"}`.

## Dependências

- Python (`requirements.txt`): Pillow (MIT-CMU), pypdf (BSD), pypdfium2 (Apache-2.0/BSD, inclui o
  PDFium), python-docx (MIT, usa lxml, BSD), reportlab (BSD), markdown-it-py (MIT).
- **ffmpeg** (programa externo, só para áudio e vídeo; não acompanha o app):
  `winget install --id Gyan.FFmpeg -e`. As compilações completas do ffmpeg são GPL; o app apenas
  executa o programa instalado pelo usuário.
- Pandoc não é necessário.

## Limitações

- Documentos: converte **texto e estrutura** (títulos, listas, tabelas, código, negrito, itálico,
  links), não o leiaute. Imagens, cabeçalhos, rodapés, notas e comentários não são levados.
- PDF digitalizado não tem texto: converta as páginas para PNG e use o OCR.
- PDF gerado usa Arial/Consolas do Windows; emojis e escritas não latinas podem não aparecer.
- Metadados de imagens (EXIF, localização) não são copiados.
- Legendas embutidas em vídeos não são levadas. HEIC/AVIF não são suportados.

## Como funciona

Áudio e vídeo rodam no processo do ffmpeg, com andamento e cancelamento. Imagens e documentos rodam
num processo Python separado. Os intermediários ficam numa pasta temporária apagada ao final.

## Reuso fora do app

```python
from featherbox.tools.conversor import logic

# chame sob `if __name__ == "__main__":` (usa multiprocessing)
outcome = logic.run(logic.Job((Path("foto.jpg"),), "pdf"), Path("trabalho"))
```
