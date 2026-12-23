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

- Python (`requirements.txt`): Pillow (MIT-CMU), pypdf (BSD), cryptography (Apache-2.0/BSD, que o
  pypdf usa em PDF cifrado com AES), pypdfium2 (Apache-2.0/BSD, inclui o
  PDFium), python-docx (MIT, usa lxml, BSD), reportlab (BSD), markdown-it-py (MIT).
- **ffmpeg** (programa externo, só para áudio e vídeo; não acompanha o app):
  `winget install --id Gyan.FFmpeg -e`. As compilações completas do ffmpeg são GPL; o app apenas
  executa o programa instalado pelo usuário. É preciso o `ffmpeg.exe`: um atalho `.cmd` ou `.bat`
  é recusado.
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

## Usar em outro projeto

A lógica não usa Qt. Este exemplo converte Markdown em DOCX, sem ffmpeg e sem internet:

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from conversor import logic

if __name__ == "__main__":  # obrigatório: a conversão roda em outro processo
    with TemporaryDirectory() as folder:
        source = Path(folder, "nota.md")
        source.write_text("# Título\n\nTexto com **negrito**.\n", "utf-8")
        outcome = logic.run(logic.Job((source,), "docx"), Path(folder, "trabalho"))
        assert outcome.name == "nota.docx"
        assert outcome.path.read_bytes().startswith(b"PK")
        print(outcome.name, outcome.after, "bytes")
```

`run` bloqueia até terminar e grava só na pasta de trabalho; mova `outcome.path` para onde quiser.
Passe `status=logic.Status()` para acompanhar e `cancel=threading.Event()` para interromper. Falhas
levantam `ConversionError`, com mensagem em português. `Job` aceita `mode="compactar"`, `quality`,
`max_side` e `merge` (várias imagens num só PDF).

Pela linha de comando:

```text
python -m conversor.cli foto.png --para pdf --saida foto.pdf
python -m conversor.cli video.mkv --para mp4 --qualidade alta --lado-maximo 1280 --saida video.mp4
python -m conversor.cli a.jpg b.jpg --compactar --qualidade baixa --saida fotos.zip
python -m conversor.cli --formatos
```

Vários arquivos geram um ZIP, menos imagens para PDF, que viram um só (use `--separar` para um por
imagem). Um arquivo existente só é trocado com `--substituir`. O andamento sai no stderr; sem
`--saida`, o resultado vai para a saída padrão. Códigos: 0 certo, 1 falha ou cancelado, 2 uso errado.

A tela, com os requisitos dela instalados, abre com `python -m conversor.ui`.
