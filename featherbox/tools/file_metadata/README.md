# Extrator de metadados (`file_metadata`)

Lê metadados sem alterar os arquivos e sem enviar nada para a internet.

- **Fotos/imagens** (JPG, PNG, WEBP, TIFF, GIF, BMP): formato, dimensões, DPI, EXIF, GPS (com
  coordenadas em graus decimais e aviso de privacidade) e textos de PNG.
- **PDF:** páginas, tamanho da primeira página, versão, dicionário de informações e XMP básico.
  PDFs protegidos pedem a senha na própria tela (ela não é gravada).
- **Áudio** (MP3, M4A/MP4, OGG, Opus, FLAC, WAV, WMA, AIFF): duração, taxa de bits, amostragem,
  canais e tags.
- **Dependências:** `Pillow` (MIT-CMU), `pypdf` (BSD-3-Clause), `tinytag` (MIT) e `cryptography`
  (Apache-2.0 ou BSD-3-Clause, para PDFs protegidos com AES), em `requirements.txt`; extra
  `pip install .[file_metadata]`.
- **Saída (`output_type`):** `json` (copiar como texto) e `arquivo:json` (botão "Gerar JSON" e
  depois Salvar).
- **Limitações:** não remove nem edita metadados; blocos binários proprietários (MakerNote) são
  omitidos; o XMP de imagens é apenas sinalizado.

## Usar em outro projeto

`logic.extract` lê um arquivo e devolve um `Report`, com seções de pares campo e valor. Não usa Qt nem
internet.

```python
import tempfile
from pathlib import Path

from PIL import Image

from file_metadata import logic

with tempfile.TemporaryDirectory() as folder:
    photo = Path(folder) / "foto.jpg"
    exif = Image.Exif()
    exif[0x010F] = "Camera Exemplo"
    exif[0x8825] = {1: "S", 2: (10.0, 30.0, 0.0), 3: "W", 4: (40.0, 15.0, 0.0)}
    Image.new("RGB", (320, 200), "red").save(photo, exif=exif)

    report = logic.extract(photo)
    data = report.as_dict()
    assert data["Imagem"]["Dimensões"] == "320 x 200 px"
    assert data["EXIF"]["Make"] == "Camera Exemplo"
    assert report.gps == (-10.5, -40.25)
    print(logic.as_text([report]))

    broken = Path(folder) / "ruim.pdf"
    broken.write_bytes(b"nada")
    try:
        logic.extract(broken)
    except logic.MetadataError as error:
        print(error)
```

Todo arquivo que não pode ser lido levanta `MetadataError`. PDF protegido levanta `PasswordError`, que
deriva dela, enquanto a senha certa não vier no segundo argumento: `logic.extract(caminho, senha)`.
`logic.export_json(relatorios)` devolve os bytes do JSON.

Pela linha de comando:

```text
python -m file_metadata.cli foto.jpg musica.mp3
python -m file_metadata.cli contrato.pdf --json --saida metadados.json
python -m file_metadata.cli protegido.pdf --pedir-senha
```

Sai o mesmo texto do botão de copiar ou, com `--json`, o mesmo JSON da tela. Arquivos com problema são
informados no stderr, e o código de saída só é 1 se nenhum foi lido. Um arquivo existente só é trocado
com `--substituir`; um dos arquivos lidos, nem assim.

A senha de PDF nunca é aceita como argumento, porque ficaria no histórico do terminal. Use
`--pedir-senha`, que pergunta sem mostrar o que é digitado, ou a variável de ambiente `PDF_SENHA`.

A tela, com os requisitos dela instalados, abre com `python -m file_metadata.ui`.
