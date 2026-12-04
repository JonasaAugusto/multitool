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

## Reuso fora do app

```python
from featherbox.tools.ocr import logic

# chame sob `if __name__ == "__main__":` (usa multiprocessing)
documents = logic.extract([Path("recibo.jpg")])
print(logic.to_text(documents))
```

## Medição

Em um conjunto sintético de textos em português (fontes pequenas, baixo contraste, JPEG forte,
sombra, perspectiva, rotação leve, fundo escuro), o erro médio por caractere ficou perto de 0,1%.
Fotos reais, papel amassado e manuscrito terão resultado pior.
