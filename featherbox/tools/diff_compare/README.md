# Comparador de diff (`diff_compare`)

Compara dois textos, dois documentos JSON ou duas imagens, totalmente offline.

- **Texto:** lado a lado, com opção de ignorar espaços extras e maiúsculas; exporta `.diff`
  unificado (sempre do texto original, sem aplicar as opções de ignorar). Até 5 MB / 20 mil linhas.
- **JSON:** diferença estrutural por caminho (`$.a.b[0]`); a ordem das chaves não conta e a ordem
  das listas pode ser ignorada. Chaves repetidas, `NaN` e `Infinity` são recusados. Exporta
  relatório `.json`.
- **Imagens:** lado a lado, com mapa das diferenças pixel a pixel, tolerância por canal e
  exportação em PNG. A orientação EXIF é aplicada; tamanhos diferentes contam como diferença.
- **Dependências:** `Pillow` (licença MIT-CMU), em `requirements.txt`; extra
  `pip install .[diff_compare]`.
- **Saída (`output_type`):** `arquivo:diff`, `arquivo:json`, `arquivo:png` (só ao pedir a
  exportação; use Salvar).
- **Parâmetros pré-configuráveis:** `modo` (`texto`, `json`, `imagem`).

## Usar em outro projeto

`logic.text_diff`, `logic.json_diff` e `logic.image_diff` fazem as três comparações. Não usam Qt nem
internet.

```python
import tempfile
from pathlib import Path

from PIL import Image

from diff_compare.logic import DiffError, image_diff, json_diff, text_diff, unified

result = text_diff("um\ndois\n", "um\ntrês\n")
assert not result.equal and result.changed == 1
assert "+três\n" in unified("um\ndois\n", "um\ntrês\n", "antigo.txt", "novo.txt")

changes = json_diff('{"a": 1, "b": 2}', '{"b": 2, "a": 3}')
assert [(c.path, c.left, c.right) for c in changes] == [("$.a", 1, 3)]

with tempfile.TemporaryDirectory() as folder:
    left, right = Path(folder) / "a.png", Path(folder) / "b.png"
    image = Image.new("RGB", (10, 10), "white")
    image.save(left)
    image.putpixel((3, 4), (0, 0, 0))
    image.save(right)
    images = image_diff(left, right)
    assert images.changed == 1 and images.box == (3, 4, 4, 5)
    (Path(folder) / "diferencas.png").write_bytes(images.diff_png)

try:
    json_diff("{", "{}")
except DiffError as error:
    print(error)
```

`text_diff` compara as linhas sem o fim delas: se só as quebras mudam (CRLF e LF), `equal` é
verdadeiro e `only_line_endings` avisa. Para ler arquivos sem alterar as quebras, use
`logic.read_text`. Imagens vão até 40 megapixels.

Pela linha de comando:

```text
python -m diff_compare.cli texto antigo.txt novo.txt
python -m diff_compare.cli json antes.json depois.json --ignorar-ordem --saida mudancas.json
python -m diff_compare.cli imagem a.png b.png --tolerancia 5 --saida diferencas.png
```

O **código de saída** é o do `diff`: 0 se iguais, 1 se diferentes e 2 em caso de erro. Na linha de
comando, CRLF e LF contam como diferença, a menos que `--ignorar-espacos` esteja ligado. O resultado
é gerado mesmo quando não há diferença: texto vazio, lista `[]` ou a imagem sem marcas. `-` no lugar
de um dos arquivos lê da entrada padrão. Um arquivo existente só é trocado com `--substituir`.

A tela, com os requisitos dela instalados, abre com `python -m diff_compare.ui`.
