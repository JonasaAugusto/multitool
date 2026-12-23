# Dividir e juntar PDF (`pdf_split_merge`)

Junta vários PDFs num só ou separa as páginas de um PDF, totalmente offline. Os originais são
abertos apenas para leitura.

- **Juntar:** adicione os arquivos, reordene (botões ou arrastando) e gere um único PDF.
- **Dividir:** uma página por arquivo; um arquivo por intervalo; extrair páginas num único PDF (na
  ordem digitada); ou um arquivo a cada N páginas. Intervalos: `1-3, 5, 8-` (`-4` = do início até
  a 4).
- **Saída (`output_type`):** `arquivo:pdf`, ou `arquivo:zip` quando há mais de um arquivo (vai para
  a área temporária; use Salvar).
- **Parâmetros pré-configuráveis:** `modo` (`juntar`/`dividir`), `paginas` (seleciona "extrair").
- **PDF protegido:** informe a senha antes de adicionar; ela fica só na memória. **A saída não é
  protegida por senha.**
- **Limitações:** assinaturas digitais deixam de valer; formulários com campos de mesmo nome podem
  se misturar ao juntar; a divisão não preserva marcadores (bookmarks). Limites: 500 MB por
  arquivo e 2000 arquivos por divisão.
- **Dependências:** `pypdf` (BSD-3-Clause) e `cryptography` (Apache-2.0 ou BSD-3-Clause, para PDFs
  protegidos com AES), em `requirements.txt`; extra `pip install .[pdf_split_merge]`.

## Usar em outro projeto

`logic.inspect` abre um PDF; `logic.merge` e `logic.split` devolvem um `Output` com o nome sugerido e os
bytes do resultado, sem gravar nada. Não usa Qt nem internet.

```python
import io
import tempfile
import zipfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from pdf_split_merge import logic


def create(path, widths):  # um PDF em branco, uma página por largura
    writer = PdfWriter()
    for width in widths:
        writer.add_blank_page(width=width, height=300)
    writer.write(path)
    return path


with tempfile.TemporaryDirectory() as folder:
    first = logic.inspect(create(Path(folder) / "a.pdf", [100, 101, 102]))
    second = logic.inspect(create(Path(folder) / "b.pdf", [200]))

    merged = logic.merge([second, first])
    pages = PdfReader(io.BytesIO(merged.data)).pages
    assert [int(page.mediabox.width) for page in pages] == [200, 100, 101, 102]

    extracted = logic.split(first, "extrair", "3, 1")
    assert extracted.name == "a-extraido.pdf" and extracted.pages == 2

    parts = logic.split(first, "blocos", block=2)
    assert parts.name == "a-dividido.zip" and parts.files == 2
    with zipfile.ZipFile(io.BytesIO(parts.data)) as archive:
        assert archive.namelist() == ["1-a-p1-2.pdf", "2-a-p3.pdf"]

    try:
        logic.split(first, "intervalos", "2-9")
    except logic.PdfError as error:
        print(error)
```

Os modos de `split` estão em `logic.SPLIT_MODES`. PDF inválido e intervalo errado levantam `PdfError`.
Para PDF protegido, use `logic.inspect(caminho, senha)`; senha ausente ou errada levanta
`PasswordError`, que deriva de `PdfError`. A senha não aparece nas mensagens nem no `repr`.

Pela linha de comando:

```text
python -m pdf_split_merge.cli juntar capa.pdf texto.pdf --saida livro.pdf
python -m pdf_split_merge.cli dividir livro.pdf --saida paginas.zip
python -m pdf_split_merge.cli dividir livro.pdf --modo extrair --paginas 1-3,5 --saida parte.pdf
python -m pdf_split_merge.cli dividir livro.pdf --modo blocos --bloco 10 --saida partes.zip
python -m pdf_split_merge.cli juntar --help
```

Os PDFs dentro do ZIP têm os mesmos nomes da tela. Ao juntar, um arquivo com problema interrompe tudo:
nada é gravado e o código de saída é 1. Um arquivo existente só é trocado com `--substituir`; um PDF de
origem, nem assim.

A senha nunca é aceita como argumento, porque ficaria no histórico do terminal. Use `--pedir-senha`,
que pergunta a de cada PDF protegido sem mostrar o que é digitado, ou a variável de ambiente
`PDF_SENHA`.

A tela, com os requisitos dela instalados, abre com `python -m pdf_split_merge.ui`.
