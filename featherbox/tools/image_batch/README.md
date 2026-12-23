# Imagens em lote (`image_batch`)

Recorta, redimensiona, aplica marca d'água e converte várias imagens de uma vez, offline.

- **Ordem das operações:** orientação EXIF, recorte, tamanho, marca d'água, formato.
- **Recorte:** por proporção (centralizado) ou cortando pixels de cada borda.
- **Tamanho:** caber em largura x altura (sem ampliar, a menos que marcado), tamanho exato ou
  percentual.
- **Marca d'água:** texto (com contorno para contraste) ou imagem; 9 posições ou repetida;
  opacidade e tamanho relativo à largura.
- **Entrada:** PNG, JPG, WEBP, BMP, TIFF, GIF (imagens animadas são recusadas), até 500 por lote.
- **Saída (`output_type`):** uma imagem, ou `arquivo:zip` para várias, com sufixo `_editado`. Vai
  para a área temporária; use Salvar. **Os originais nunca são alterados**, e o Salvar da tela
  recusa gravar por cima deles. EXIF/GPS não são copiados (só o perfil de cor).
- **Parâmetros pré-configuráveis:** `largura`, `altura`, `formato`, `marca`.
- **Dependências:** `Pillow` (MIT-CMU), em `requirements.txt`; extra `pip install .[image_batch]`.

## Usar em outro projeto

`logic.process` edita uma imagem e devolve o nome sugerido e os bytes; `logic.run_batch` faz um lote
e grava o resultado na pasta que você indicar. Não usa Qt nem internet.

```python
import tempfile
from pathlib import Path

from PIL import Image

from image_batch.logic import ImageError, Options, process, run_batch

with tempfile.TemporaryDirectory() as folder:
    photos = [Path(folder) / "a.png", Path(folder) / "b.png"]
    for photo in photos:
        Image.new("RGB", (400, 200), "#1a237e").save(photo)
    output = Path(folder) / "saida"
    output.mkdir()

    name, data = process(photos[0], Options(resize="fit", width=100, format="webp"))
    assert name == "a_editado.webp"
    (output / name).write_bytes(data)
    with Image.open(output / name) as edited:
        assert edited.size == (100, 50)

    result = run_batch(photos, Options(crop="aspect", aspect=(1, 1), text="Loja"), output)
    assert result.count == 2 and result.errors == []
    assert result.path.name == "imagens-editadas.zip"

    try:
        process(photos[0], Options())
    except ImageError as error:
        print(error)
```

Um lote de uma imagem gera a própria imagem; de várias, um ZIP. Arquivo ruim entra em `errors` e não
interrompe um lote de várias. `run_batch` troca um resultado de mesmo nome que já esteja na pasta:
use uma pasta de saída vazia, separada dos originais. Limites: 500 imagens por lote e 100
megapixels por imagem.

A marca em texto usa Arial, Segoe UI ou DejaVu Sans, a primeira que o sistema tiver. Sem nenhuma
delas, usa a fonte do Pillow, que não tem acentos.

Pela linha de comando:

```text
python -m image_batch.cli foto.jpg --largura 1200 --saida menor.jpg
python -m image_batch.cli fotos --proporcao 1:1 --marca "Minha loja" --formato webp --saida prontas.zip
python -m image_batch.cli --help
```

Uma pasta vale pelas imagens que estão diretamente nela. Arquivos com problema são informados no
stderr, e o código de saída só é 1 se nenhuma imagem foi gerada. Um arquivo existente só é trocado
com `--substituir`; um original, nem assim.

A tela, com os requisitos dela instalados, abre com `python -m image_batch.ui`.
