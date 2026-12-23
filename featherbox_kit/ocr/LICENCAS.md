# Licenças do OCR

O código desta pasta é do Featherbox (MIT). Ele usa os pacotes e modelos abaixo, que não são
copiados para cá: vêm da instalação do `rapidocr`. Fontes conferidas em 23/12/2026.

## RapidOCR 3.10.0 (Apache-2.0)

- O pacote instalado declara `Apache-2.0` e traz o texto em
  `rapidocr-3.10.0.dist-info/licenses/LICENSE`, com o aviso
  "Copyright (c) 2021 RapidOCR Authors. All rights reserved."
- Página do autor: <https://github.com/RapidAI/RapidOCR/blob/main/LICENSE>, também Apache-2.0.

## Modelos PP-OCRv6 "small" (Apache-2.0)

Os pesos são da Baidu e dos autores do PaddleOCR. O RapidOCR os converteu para ONNX e os distribui
dentro do próprio pacote; `engine.py` usa só estes dois e nunca baixa outro.

| Arquivo em `rapidocr/models` | Modelo original | SHA-256 |
|---|---|---|
| `PP-OCRv6_det_small.onnx` | [PP-OCRv6_small_det](https://huggingface.co/PaddlePaddle/PP-OCRv6_small_det) | `090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f` |
| `PP-OCRv6_rec_small.onnx` | [PP-OCRv6_small_rec](https://huggingface.co/PaddlePaddle/PP-OCRv6_small_rec) | `6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884` |

- Os SHA-256 foram calculados nos arquivos instalados e são os que o RapidOCR publica.
- As duas páginas do modelo original declaram `license: apache-2.0`.
- Licença do PaddleOCR: <https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE>.
- O RapidOCR explica origem, conversão e autoria em
  `rapidocr-3.10.0.dist-info/licenses/MODEL_LICENSES.md`.

Quem redistribuir os modelos deve incluir o texto da Apache-2.0 e manter os avisos de autoria. O
RapidOCR sugere este aviso para os arquivos convertidos:

> Converted from an official PaddleOCR model to the indicated inference format and packaged for use
> with RapidOCR. The upstream model weights are copyright Baidu and/or the applicable PaddleOCR
> rights holders and are licensed under the Apache License, Version 2.0.

**Não verificado:** os dados usados no treino dos modelos e se a conversão do RapidOCR gera os
mesmos resultados que os arquivos ONNX publicados pela PaddlePaddle.

## Outros pacotes

O pacote `onnxruntime` 1.31.1, que executa os modelos, declara `MIT`. As demais dependências do
RapidOCR têm licenças próprias; confira as do seu ambiente antes de distribuir um executável.
