# Aumentar resolução (`ampliar_imagem`)

Deixa uma imagem 2 ou 4 vezes maior com o Real-ESRGAN, neste computador. O original só é lido.

**A IA inventa os detalhes que faltam.** Uma letra pequena pode virar outra, e um rosto pode mudar. O
resultado não serve como prova, nem para ler placa ou documento, nem para identificar alguém.

| Qualidade | Modelo | Tamanho | Origem da conversão para ONNX |
|---|---|---|---|
| Rápida (`rapido`, padrão) | realesr-general-x4v3 | 5 MB | [Heliosoph/realesrgan-onnx](https://huggingface.co/Heliosoph/realesrgan-onnx) |
| Máxima (`maximo`, lento) | RealESRGAN_x4plus | 64 MB | [SceneWorks/real-esrgan-onnx](https://huggingface.co/SceneWorks/real-esrgan-onnx) |

Os dois são de Xintao Wang, sob a licença BSD-3-Clause; a conversão é de terceiros. Cada um só é baixado
por clique, ou com `--baixar-modelo`, e um download interrompido continua de onde parou. A revisão e o
SHA-256 são fixos. Veja [LICENCAS.md](LICENCAS.md).

- **Entrada:** PNG, JPEG, WebP, BMP e TIFF, com uma imagem só, de até 25 megapixels.
- **Saída (`output_type`):** `arquivo:png`, `arquivo:jpg` ou `arquivo:webp`, de até 100 megapixels. WebP vai
  até 16.383 pixels de lado, e JPEG não guarda transparência.
- **2x** é feito em 4x e reduzido: leva quase o mesmo tempo.
- **Ficam:** o perfil de cor, a transparência e a posição da foto.
- **Saem:** os dados da câmera e a localização (EXIF e GPS), e o HDR de fotos de celular, com aviso. Cor de
  16 bits vira 8, e CMYK vira RGB.
- **Parâmetro pré-configurável:** `fator`, "2" ou "4", que só marca a opção.
- **Privacidade:** a imagem não sai do computador, e nem o caminho nem o nome vão para o log.

## Tempo e memória

Só usa o processador, não a placa de vídeo. Medido num computador de 12 threads, com outros programas
abertos: são tempos aproximados. A tela calcula o tempo restante pelos pedaços já prontos.

| Caso | Tempo | Pico de memória |
|---|---|---|
| Rápida, 700 x 500, 4x | 7 s | 0,3 GB |
| Rápida, 1000 x 750, 4x | 18 s | não medido |
| Rápida, 5000 x 5000, 2x (100 megapixels) | 9 min | 1,4 GB |
| Máxima, 700 x 500, 4x | 2 min e 28 s | 1,8 GB |
| Máxima, 1000 x 750, 4x | cerca de 5 min | não medido |

A ampliação roda em outro processo, com teto de 4 GB, e não começa com menos de 2,5 GB livres. Cancelar
encerra esse processo na hora e não deixa arquivo.

A imagem é feita em pedaços com sobreposição. Na emenda, a diferença medida foi de até 1 nível em 255 na
rápida e de até 4 na máxima: não aparece a olho.

## Usar em outro projeto

`tiles.upscale` amplia por pedaços com qualquer rede de 4x. Aqui, uma rede falsa que só repete os pontos:

```python
import numpy as np

from ampliar_imagem import tiles


def repeat(piece):
    return piece.repeat(4, axis=2).repeat(4, axis=3)


image = np.random.default_rng(1).integers(0, 256, (90, 130, 3), np.uint8)
bigger = tiles.upscale(image, repeat, 4, tile=64, overlap=8)
assert (bigger == image.repeat(4, axis=0).repeat(4, axis=1)).all()
```

Com o modelo baixado, do arquivo ao arquivo:

```text
from pathlib import Path

from ampliar_imagem import logic
from featherbox_kit.files import saving_to

if __name__ == "__main__":  # obrigatório: a ampliação abre outro processo
    options = logic.Options(factor=4, quality="rapido")
    models = logic.default_models_dir(quality="rapido")
    with saving_to(Path("maior.png")) as partial:
        result = logic.enlarge(Path("foto.jpg"), partial, options, models)
```

`enlarge` bloqueia e aceita `cancel=threading.Event()` e `status=logic.Status()`, com a etapa, o andamento e
os segundos restantes. `compare.view` devolve o mesmo pedaço da original e da ampliada, em PNG.

Pela linha de comando:

```text
python -m ampliar_imagem.cli --baixar-modelo --qualidade rapido
python -m ampliar_imagem.cli foto.jpg --saida maior.png
python -m ampliar_imagem.cli foto.jpg --fator 4 --qualidade maximo --saida maior.png
```

A tela, com os requisitos dela instalados, abre com `python -m ampliar_imagem.ui`.
