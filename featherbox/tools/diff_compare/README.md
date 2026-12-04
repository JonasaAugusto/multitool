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
- **Reuso fora do app:**

```python
from featherbox.tools.diff_compare import logic

logic.json_diff('{"a": 1}', '{"a": 2}')  # [Change(path='$.a', kind='changed', left=1, right=2)]
```
