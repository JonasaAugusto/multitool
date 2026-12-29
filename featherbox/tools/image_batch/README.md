# Imagens em lote (`image_batch`)

Recorta, redimensiona, aplica marca d'água, converte e tira o fundo de várias imagens de uma vez, neste
computador. Só os downloads do modelo que separa o assunto e do complemento da placa de vídeo
usam a internet, e só a pedido.

- **Ordem das operações:** orientação EXIF, fundo, recorte, tamanho, marca d'água, formato.
- **Fundo:** transparente ou trocado por uma cor. JPG, BMP e GIF não guardam transparência: com eles
  no lote e "manter o original", tudo sai em PNG, e a tela e a linha de comando avisam antes.
- **Recorte:** por proporção (no centro da imagem ou no assunto, com folga) ou cortando pixels de cada
  borda.
- **Prévia e lote:** a prévia mostra uma imagem antes do lote; o lote mostra o andamento e pode ser
  cancelado, sem deixar arquivo. Imagem com erro ou sem assunto claro é listada, e as outras seguem.
- **Tamanho:** caber em largura x altura (sem ampliar, a menos que marcado), tamanho exato ou
  percentual.
- **Marca d'água:** texto (com contorno para contraste) ou imagem; 9 posições ou repetida;
  opacidade e tamanho relativo à largura.
- **Entrada:** PNG, JPG, WEBP, BMP, TIFF, GIF (imagens animadas são recusadas), até 500 por lote.
- **Saída (`output_type`):** uma imagem, ou `arquivo:zip` para várias, com sufixo `_editado`. Vai
  para a área temporária; use Salvar. **Os originais nunca são alterados**, e o Salvar da tela
  recusa gravar por cima deles. EXIF/GPS não são copiados (só o perfil de cor).
- **Parâmetros pré-configuráveis:** `largura`, `altura`, `formato`, `marca`.
- **Dependências:** `Pillow` (MIT-CMU). Só para o fundo e o recorte no assunto: `numpy`
  (BSD-3-Clause) e `onnxruntime` (MIT); só para baixar o modelo: `httpx` (BSD-3-Clause). Estão em
  `requirements.txt`; extra `pip install .[image_batch]`.

## Modelos do assunto

| Opção | Modelo | Download | Por imagem | Pico de memória |
|---|---|---|---|---|
| `rapido` | U²-Net-p | 4,6 MB | 0,2 a 0,6 s | 329 MB |
| `melhor` | U²-Net | 176 MB | 0,4 a 1,1 s | 531 MB |

Medido num processador de 12 núcleos, com imagens pequenas e outros programas abertos. Um PNG de 100
megapixels com transparência chegou a 1,2 e 1,4 GB. A memória não cresce com o tamanho do lote.

### Placa de vídeo (opcional)

O complemento é o `onnxruntime-directml` 1.24.4, da Microsoft: funciona em placas NVIDIA, AMD e Intel. Não faz parte do Featherbox.

- **Só é baixado por clique** (24 MB), ou com `--instalar-placa-de-video`, do endereço oficial, com
  SHA-256 fixo. Só fica instalado se a placa passar num teste real.
- **Privacidade:** as imagens continuam neste computador. Mas os termos do DirectML dizem que ele pode
  coletar dados de uso e enviá-los à Microsoft, e não encontramos como desligar isso só nele. O aviso
  aparece antes do download.
- **O resultado é o mesmo:** nas medidas, a diferença para o processador foi de até 1 nível em 255.
- **Se a placa falhar**, o trabalho é refeito no processador, com aviso.
- Medido só numa NVIDIA (RTX 4060 Ti). AMD e Intel com DirectX 12 devem funcionar, mas não foram medidas.
- Vale para o Windows de 64 bits com Python 3.12, que é o do aplicativo.

Abrir o modelo na placa demora mais, então ela só é usada a partir de 8 imagens no `rapido` e de 4 no
`melhor`. Separar o assunto, com fotos de 6 megapixels e outros programas abertos:

| Imagens | `rapido`: processador | `rapido`: placa | `melhor`: processador | `melhor`: placa |
|---|---|---|---|---|
| 4 | 1,3 s | 1,4 s | 2,3 s | 1,7 s |
| 8 | 2,1 s | 1,5 s | não medido | não medido |
| 24 | 5,4 s | 2,0 s | 9,7 s | 2,4 s |

**Licença dos modelos:** o autor diz que os modelos seguem a Apache-2.0 do repositório, mas recomenda conferir
também a do conjunto de fotos de treino, o DUTS, cuja página não indica uma licença. Decida se isso
serve ao seu uso, sobretudo o comercial. Detalhes em [LICENCAS.md](LICENCAS.md).

**Limites:**

- O contorno vem de uma máscara de 320 x 320 pontos: cabelo fino, pelo, vidro e detalhe pequeno
  ficam suaves ou somem, e pode sobrar um pouco da cor do fundo antigo na borda. Confira a prévia.
- Assunto da cor do fundo pode sair cortado; vários objetos em destaque contam como um só.
- Imagem em que o assunto ocupa menos de 0,1% ou mais de 98% fica de fora, como não identificada.
- Textura ou ruído muito colorido pode ser tomado por assunto, mais no modelo rápido.
- Se o assunto não couber na proporção pedida, ele é cortado e a imagem aparece com aviso.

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

Para tirar o fundo ou recortar no assunto, separe-o antes com `background.masks`, que usa um processo
à parte: o programa precisa da guarda `if __name__ == "__main__":`.

```python
import threading
from pathlib import Path

from featherbox_kit.download import Progress
from image_batch import background
from image_batch.logic import Options, run_batch

if __name__ == "__main__":
    model, folder = background.MODELS["rapido"], background.default_models_dir()
    if background.locate(folder, model) is None:  # pergunte ao usuário antes de baixar
        background.download(folder, model, Progress(), threading.Event())
    photos = sorted(Path("fotos").glob("*.jpg"))
    options = Options(background="transparent", format="png", crop="subject", aspect=(4, 5))
    masks = background.masks(photos, model, folder)  # por imagem: a máscara ou o motivo da falha
    result = run_batch(photos, options, Path("prontas"), masks=masks)
    print(result.path, result.errors, result.warnings)
```

`masks` também aceita `gpu=featherbox_kit.gpu.locate(folder)` e `warn`, que recebe o aviso se a placa
falhar. `masks` e `run_batch` aceitam `cancel`, um `threading.Event`, e então levantam `ProcessCancelled`.

A marca em texto usa Arial, Segoe UI ou DejaVu Sans, a primeira que o sistema tiver. Sem nenhuma
delas, usa a fonte do Pillow, que não tem acentos.

Pela linha de comando:

```text
python -m image_batch.cli foto.jpg --largura 1200 --saida menor.jpg
python -m image_batch.cli fotos --proporcao 1:1 --marca "Minha loja" --formato webp --saida prontas.zip
python -m image_batch.cli --baixar-modelo --modelo-fundo rapido
python -m image_batch.cli fotos --fundo transparente --saida sem-fundo.zip
python -m image_batch.cli fotos --fundo transparente --placa-de-video --saida sem-fundo.zip
python -m image_batch.cli fotos --fundo "#ffffff" --recorte assunto --proporcao 4:5 --folga 10 --saida loja.zip
python -m image_batch.cli --help
```

Sem o modelo, `--fundo` e `--recorte assunto` param com código 1 e informam tamanho e licença; nada é
baixado sem `--baixar-modelo`. Escreva a cor entre aspas: em vários terminais, `#` inicia comentário.

Uma pasta vale pelas imagens que estão diretamente nela. Arquivos com problema são informados no
stderr, e o código de saída só é 1 se nenhuma imagem foi gerada. Um arquivo existente só é trocado
com `--substituir`; um original, nem assim.

A tela, com os requisitos dela instalados, abre com `python -m image_batch.ui`.
