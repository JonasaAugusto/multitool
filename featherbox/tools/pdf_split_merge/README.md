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
- **Dependências:** `pypdf` (BSD-3-Clause), em `requirements.txt`; extra
  `pip install .[pdf_split_merge]`. AES usa `cryptography`, já presente no núcleo.
- **Reuso fora do app:** `logic.split(logic.inspect(Path("a.pdf")), "extrair", "1-3").data`.
