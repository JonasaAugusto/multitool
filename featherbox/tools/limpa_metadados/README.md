# Limpar metadados (`limpa_metadados`)

Cria cópias de fotos, documentos, áudio e vídeo sem os dados escondidos que dizem quem fez, onde,
quando e com qual aparelho. Tudo é feito neste computador, sem internet.

- **Entrada:** um ou vários arquivos, até 500 por vez na tela.
- **Saída:** uma cópia de cada um, com `-sem-metadados` no nome, na pasta que você escolher. Se o nome
  já existir, a tela numera a cópia; nenhum arquivo é trocado. **O original nunca é alterado.**
- **Relatório:** para cada arquivo, o que foi removido e o que restou. **Leia o que restou**: nem
  todo dado pode ser tirado, e a ferramenta só lista o que reconhece.
- Imagem, som e texto não são recodificados. Antes de ser entregue, a cópia é relida e comparada com o
  original; se algo não confere, nada é salvo.

## O que sai e o que fica

| Formato | Sai | Fica |
|---|---|---|
| JPEG, PNG, WebP | local (GPS), autor, câmera, datas, programa, comentários, miniatura | perfil de cor, resolução, orientação da foto |
| PDF | autor, título, programa, datas, identificador, versões anteriores, dados das fotos JPEG internas | comentários, anexos, formulários, camadas, JavaScript e as outras imagens, como estão |
| DOCX, XLSX, PPTX | autor, empresa, datas, programa, propriedades próprias, miniatura, dados das fotos internas | comentários, revisões e seus autores, itens ocultos, vínculos, anexos |
| MP3, M4A, FLAC, OGG, Opus, WAV | título, artista, comentário, datas, letra, capa, capítulos | marcas genéricas do formato |
| MP4, M4V, MOV, MKV, WebM | título, local, aparelho, datas, capa, capítulos, anexos e faixas de dados (como a de GPS) | rotação, legendas e marcas genéricas do formato |

Assinatura digital não sobrevive à limpeza. A ferramenta pergunta antes; a cópia fica sem ela.

## Limites

- O conteúdo visível não muda: rostos, placas, vozes, textos e lugares continuam lá. O nome do
  arquivo também: a cópia herda o do original.
- Áudio e vídeo: dados que o gravador pôs dentro do próprio som ou da imagem, como o nome do
  codificador, só sairiam recodificando. Idioma e nome das faixas se perdem. Um vídeo preparado para
  começar a tocar durante o download pode deixar de ter essa preparação. Dados desconhecidos colados
  depois do som de um MP3 ou FLAC podem passar; etiquetas ID3, APE e Lyrics3 são removidas.
- Imagens: até 500 MB. Orientação gravada só em XMP se perde. HEIC, GIF e TIFF não são aceitos.
- PDF: até 300 MB e 5 minutos. PDF com senha não é aceito. Imagem embutida no texto da página e nome
  dentro de fonte não são examinados.
- Office: até 500 MB. Arquivos com macros, com senha ou nos formatos antigos (`.doc`, `.xls`, `.ppt`)
  não são aceitos. O conteúdo dos anexos não é limpo.
- Áudio e vídeo: até 20 GB. É preciso espaço livre do tamanho do arquivo.

## Dependências

- `pypdf` (BSD-3-Clause), em `requirements.txt`.
- Áudio e vídeo usam o `ffmpeg` e o `ffprobe`, programas externos que você instala
  (`winget install --id Gyan.FFmpeg -e`). Sem eles, os outros formatos continuam funcionando. Eles só
  podem abrir o arquivo escolhido e no formato esperado: uma lista de reprodução disfarçada de vídeo é
  recusada, e nada é buscado na rede.

## Usar em outro projeto

`logic.clean` grava a cópia no caminho indicado e devolve o relatório. Não usa Qt nem internet. O PDF é
limpo em outro processo, com limite de memória e de tempo: por isso o programa precisa da guarda
`if __name__ == "__main__":`. Num executável do PyInstaller, chame também
`multiprocessing.freeze_support()` no começo.

```python
import tempfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from featherbox_kit.files import saving_to
from limpa_metadados import logic
from limpa_metadados.report import CleanError


def main():
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "contrato.pdf"
        writer = PdfWriter()
        writer.add_blank_page(200, 200)
        writer.add_metadata({"/Author": "Fulana de Teste"})
        writer.write(source)

        copy = source.with_name(logic.suggested_name(source))
        try:
            with saving_to(copy) as partial:  # em erro, nada fica pela metade
                report = logic.clean(source, partial)
        except CleanError as error:
            raise SystemExit(str(error)) from error

        for item in report.removed:
            print("Removido:", item.name, item.detail)
        for item in report.remaining:
            print("Restou:", item.name, item.detail)
        assert "Fulana de Teste" in [item.detail for item in report.removed]
        assert "/Author" not in (PdfReader(copy).metadata or {})
        assert PdfReader(source).metadata.author == "Fulana de Teste"


if __name__ == "__main__":
    main()
```

`NeedsConsent`, um `CleanError`, avisa que a assinatura digital se perderia; para aceitar, passe
`accept_loss=True`. `cancel` recebe um `threading.Event`.

Pela linha de comando:

```text
python -m limpa_metadados.cli limpar foto.jpg
python -m limpa_metadados.cli limpar foto.jpg contrato.pdf video.mp4 --pasta limpos
python -m limpa_metadados.cli limpar contrato.docx --saida copia.docx --aceitar-perda --json
python -m limpa_metadados.cli limpar --help
```

Sem `--pasta` nem `--saida`, só mostra o que sairia e o que ficaria. Um arquivo com problema não
impede os outros, e o código de saída é 1. Um arquivo existente só é trocado com `--substituir`; um
original, nem assim.

A tela, com os requisitos dela instalados, abre com `python -m limpa_metadados.ui`.
