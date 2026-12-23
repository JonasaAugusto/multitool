# Extrator de texto (`ocr`)

Extrai o texto de fotos, capturas de tela e documentos escaneados, com bom suporte a português, no
próprio computador. Funciona sem internet: os modelos vêm dentro do pacote Python.

- **Entrada:** imagens png, jpg, webp, bmp, tiff (várias páginas) ou gif (primeiro quadro), uma ou
  várias, ou uma imagem copiada ("Colar imagem copiada").
- **Saída (`output_type`):** `texto` (editável e copiável na tela), `arquivo:txt` e `arquivo:json`
  (trechos com posição e confiança). Vai para a área temporária; use Salvar.
- **Parâmetros pré-configuráveis:** `formato` (`txt`/`json`), `disposicao`
  (`linhas`/`paragrafos`).

## Motor e licenças

Modelos PP-OCRv6 "small" (PaddleOCR, Apache-2.0) executados na CPU por `rapidocr` (Apache-2.0) e
ONNX Runtime (MIT, com a telemetria desativada). Dependências em `requirements.txt`; o `rapidocr`
traz ainda `opencv-python-headless` (Apache-2.0; a DLL do FFmpeg, LGPL, que vem no wheel não é usada nem
vai no executável),
`shapely` (BSD; inclui a GEOS, LGPL), `pyclipper` (MIT) e `omegaconf` (BSD).

Origem e licença dos modelos: `featherbox_kit/ocr/LICENCAS.md`.

No executável, o `packaging/featherbox.spec` inclui os dados do pacote `rapidocr` (arquivos
`.yaml` e modelos).

## Comportamento

- Roda num processo separado; a memória volta ao sistema ao terminar.
- Correções feitas na tela entram no `.txt` salvo; o `.json` traz sempre o reconhecimento
  original. Mudar a disposição refaz o texto e descarta as correções.
- Imagens deitadas ou de cabeça para baixo são detectadas quando a primeira leitura é duvidosa.
- Capturas muito altas são lidas em faixas.
- Imagem colada vira um PNG temporário, apagado ao fim da leitura.

## Limitações

- Texto em colunas é lido linha a linha, atravessando as colunas (bom para recibos e tabelas, ruim
  para jornais).
- Não preserva formatação nem reconhece fórmulas. Manuscrito é pouco confiável.
- PDF não é aceito: use o conversor para gerar PNG das páginas.
- No modo "unir em parágrafos", o hífen de fim de linha é mantido ("quinta-feira"), inclusive
  quando era apenas separação de sílabas.

## Usar em outro projeto

`logic.extract` recebe os caminhos das imagens e devolve um documento por arquivo; `logic.to_text` e
`logic.to_json` montam a saída. Não usa Qt nem internet. A leitura roda em outro processo, por isso
o programa que chama precisa da guarda `if __name__ == "__main__":`.

```python
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ocr import logic


def main():
    with tempfile.TemporaryDirectory() as folder:
        picture = Path(folder) / "aviso.png"
        image = Image.new("RGB", (760, 120), "white")
        font = ImageFont.load_default(40)  # a fonte que vem no Pillow não tem acentos
        ImageDraw.Draw(image).text((30, 35), "Total do recibo: R$ 1.234,56", "black", font)
        image.save(picture)

        documents = logic.extract([picture])
        text = logic.to_text(documents)
        assert "1.234,56" in text
        print(text)

        try:
            logic.extract([Path(folder) / "nao-existe.png"])
        except logic.OcrError as error:
            print(error)


if __name__ == "__main__":
    main()
```

- `extract` bloqueia até terminar: em uma interface, chame em outra thread. `cancel` recebe um
  `threading.Event`, e `on_status` uma função chamada a cada avanço.
- Com vários arquivos, o que não pôde ser lido volta com `error` preenchido; com um só, `extract`
  levanta `OcrError`, com mensagem em português.
- `to_text(documents, "paragrafos")` une as linhas; `to_json` traz posição e confiança.
- Outra ferramenta que só precise do OCR usa direto `featherbox_kit.ocr.runner.extract`.

Pela linha de comando:

```text
python -m ocr.cli foto.png
python -m ocr.cli pagina1.png pagina2.png --disposicao paragrafos --saida texto.txt
python -m ocr.cli recibo.jpg --formato json > recibo.json
```

O andamento e os avisos vão para o stderr. Um arquivo ruim não impede a leitura dos outros; o código
de saída é 1 se nenhum foi lido. Um destino existente só é trocado com `--substituir`. No PowerShell
5, prefira `--saida`, porque `>` altera o conteúdo.

A tela, com os requisitos dela instalados, abre com `python -m ocr.ui`.

## Medição

Em um conjunto sintético de textos em português (fontes pequenas, baixo contraste, JPEG forte,
sombra, perspectiva, rotação leve, fundo escuro), o erro médio por caractere ficou perto de 0,1%.
Fotos reais, papel amassado e manuscrito terão resultado pior.
