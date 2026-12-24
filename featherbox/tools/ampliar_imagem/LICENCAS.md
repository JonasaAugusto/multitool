# Licenças da ampliação de imagem

O código desta pasta é do Featherbox (MIT). Ele usa os pesos abaixo, que **não acompanham a cópia**:
são baixados só a pedido. Fontes conferidas em 24/12/2026.

## Autor: Real-ESRGAN, de Xintao Wang (BSD-3-Clause)

- Código e pesos originais: <https://github.com/xinntao/Real-ESRGAN>. Os pesos são publicados nas
  versões do mesmo repositório e listados em `docs/model_zoo.md`.
- O preparo da entrada e da saída (RGB de 0 a 1, limite e arredondamento) segue `realesrgan/utils.py`
  do autor. Nenhum trecho foi copiado.

## Conversões para ONNX, feitas por terceiros

| Opção | Rede | Origem do arquivo | Revisão | Tamanho |
|---|---|---|---|---|
| `rapido` | `realesr-general-x4v3` | [Heliosoph/realesrgan-onnx](https://huggingface.co/Heliosoph/realesrgan-onnx), `realesr-general-x4v3.onnx` | `488e5dda07333179f229a6205d92135eea4c25e9` | 4,9 MB |
| `maximo` | `RealESRGAN_x4plus` | [SceneWorks/real-esrgan-onnx](https://huggingface.co/SceneWorks/real-esrgan-onnx), `real_esrgan_x4.onnx` | `09f741bac80a246b407da3ee902bf5f3291b602f` | 67 MB |

- Os arquivos ONNX **não são do autor**. Quem converteu declara a mesma licença e aponta a origem.
- O SHA-256 é conferido ao baixar e de novo antes de cada uso.

## Texto da licença

Copiado de <https://github.com/xinntao/Real-ESRGAN/blob/master/LICENSE>:

```text
BSD 3-Clause License

Copyright (c) 2021, Xintao Wang
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
