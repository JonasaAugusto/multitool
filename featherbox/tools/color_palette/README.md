# Paleta de cores (`color_palette`)

Extrai as cores principais de uma foto ou print e mostra os códigos hexadecimais com o percentual
de cada uma. Tudo offline.

- **Entrada:** arquivo de imagem (PNG, JPG, WEBP, BMP, GIF, TIFF) ou imagem colada da área de
  transferência; quantidade de cores (2 a 16) e diferença mínima entre elas.
- **Como escolhe:** amostra a imagem sem misturar pixels, agrupa tons quase idênticos e escolhe,
  das mais frequentes às menos, cores **que existem na imagem** e sejam distintas entre si.
  Pixels transparentes são ignorados; em GIF animado vale o primeiro quadro.
- **Saída (`output_type`):** `texto` (copiar), `arquivo:css`, `arquivo:json`, `arquivo:png`
  (gerados sob pedido; use Salvar). Há também exportação `.txt`.
- **Parâmetros pré-configuráveis:** `cores`.
- **Dependências:** `Pillow` (MIT-CMU), em `requirements.txt`; extra `pip install .[color_palette]`.

## Usar em outro projeto

`logic.extract` recebe o caminho ou os bytes de uma imagem e devolve as cores, da mais à menos
presente. Não usa Qt nem internet.

```python
import io

from PIL import Image

from color_palette.logic import PaletteError, export, extract

image = Image.new("RGB", (100, 100), "#112233")
image.paste("#F0F0F0", (0, 0, 100, 25))
buffer = io.BytesIO()
image.save(buffer, "PNG")

palette = extract(buffer.getvalue(), 4)  # ou extract(Path("foto.jpg"), 4)
assert [color.hex for color in palette.swatches] == ["#112233", "#F0F0F0"]
assert round(palette.swatches[0].percent) == 75
assert b"--color-1: #112233;" in export(palette.swatches, "css")

try:
    extract(b"isto nao e uma imagem")
except PaletteError as error:
    print(error)
```

`extract` aceita de 2 a 16 cores e `min_distance` de 0 a 300; pode devolver menos cores que o
pedido. `export` gera `css`, `json`, `png` ou `txt`. Entrada inválida, ou acima de 60 megapixels,
levanta `PaletteError`, com mensagem em português.

Pela linha de comando:

```text
python -m color_palette.cli foto.jpg --cores 5
python -m color_palette.cli foto.jpg --saida paleta.css
python -m color_palette.cli foto.jpg --formato json
```

Sem `--saida`, a lista sai na saída padrão. `-` no lugar da imagem lê da entrada padrão. Um arquivo
existente só é trocado com `--substituir`.

A tela, com os requisitos dela instalados, abre com `python -m color_palette.ui`.
