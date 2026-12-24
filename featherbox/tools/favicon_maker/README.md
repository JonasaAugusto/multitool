# Favicons e ícones (`favicon_maker`)

A partir de uma imagem (PNG, JPG, WEBP, BMP, GIF, TIFF ou SVG), gera um ZIP pronto para um site,
totalmente offline:

| Arquivo | Uso |
|---|---|
| `favicon.ico` (16, 32, 48) | navegadores |
| `favicon-16x16/32x32/48x48/96x96.png` | navegadores |
| `apple-touch-icon.png` (180, opaco) | iOS |
| `android-chrome-192x192/512x512.png` | Android / PWA |
| `maskable-icon-512x512.png` | ícone adaptável (área segura) |
| `mstile-150x150.png` | Windows (blocos) |
| `app.ico` (16 a 256) | programas para Windows |
| `site.webmanifest`, `head.html` | manifesto e trecho HTML |

Os caminhos do manifesto e do HTML supõem os arquivos na raiz do site (`/`).

- **Opções:** enquadrar a imagem inteira ou recortar o centro; margem; fundo transparente ou
  pintado; cor de fundo dos ícones opacos; cor do tema; nome do site.
- **Recomendado:** imagem quadrada de 512 px ou mais (o app avisa quando não for).
- **SVG:** é desenhado pelo Qt, que suporta o perfil SVG Tiny; filtros e efeitos avançados podem
  sair diferentes do navegador.
- **Saída (`output_type`):** `arquivo:zip` (use Salvar) e `texto` (trecho HTML).
- **Parâmetros pré-configuráveis:** `nome`.
- **Dependências:** `Pillow` (MIT-CMU), em `requirements.txt`; extra `pip install .[favicon_maker]`.

## Usar em outro projeto

`logic.generate` recebe o caminho ou os bytes de uma imagem e devolve o ZIP, a lista de arquivos, o
trecho HTML e os avisos. Não usa Qt nem internet.

```python
import io
import zipfile

from PIL import Image

from favicon_maker.logic import IconError, Options, generate

buffer = io.BytesIO()
Image.new("RGB", (512, 512), "#1a237e").save(buffer, "PNG")

icons = generate(buffer.getvalue(), Options(name="Minha loja", padding=10, theme="#1a237e"))
with zipfile.ZipFile(io.BytesIO(icons.data)) as archive:
    assert archive.namelist() == icons.files
    assert "favicon.ico" in icons.files and "site.webmanifest" in icons.files
assert "apple-touch-icon.png" in icons.html
assert icons.warnings == []

try:
    generate(buffer.getvalue(), Options(theme="azul"))
except IconError as error:
    print(error)
```

**Imagens dentro do SVG** precisam estar incorporadas a ele, em PNG ou JPEG.

**SVG precisa da tela.** Quem desenha o SVG é o Qt, em `ui.render_svg`. Sem o PySide6, a entrada
tem de ser uma imagem comum: PNG, JPG, WEBP, BMP, GIF ou TIFF, de até 60 megapixels.

Pela linha de comando:

```text
python -m favicon_maker.cli logo.png --saida icones.zip
python -m favicon_maker.cli logo.png --nome "Minha loja" --margem 10 --tema "#1a237e" --saida icones.zip
```

`--enquadramento recortar` corta o centro de uma imagem que não é quadrada; `--fundo` pinta todos os
ícones e `--fundo-opaco`, só os da Apple e o maskable. Os avisos saem no stderr. Um arquivo
existente só é trocado com `--substituir`.

A tela, com os requisitos dela instalados, abre com `python -m favicon_maker.ui`.
