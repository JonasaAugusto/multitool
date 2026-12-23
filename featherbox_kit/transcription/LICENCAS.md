# Licenças do motor de transcrição

O código desta pasta é do Featherbox (MIT). Ele deriva ou depende do que está abaixo. Fontes
conferidas em 23/12/2026.

## Algoritmo: openai/whisper (MIT)

`engine.py` segue o algoritmo do Whisper original: janelas de 30 s, marcações de tempo, nova
tentativa com temperatura maior e cálculo do espectrograma. Texto copiado de
<https://github.com/openai/whisper/blob/main/LICENSE>:

```text
MIT License

Copyright (c) 2022 OpenAI

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Pesos do modelo: Systran/faster-whisper-large-v3 (MIT)

- Não acompanham o código: são baixados só a pedido, cerca de 3,09 GB.
- Origem: <https://huggingface.co/Systran/faster-whisper-large-v3>, revisão fixa
  `edaa852ec7e145841d8ffdb056a99866b5f0a478`.
- A página do modelo, nessa revisão, declara `license: mit` e diz que é a conversão de
  `openai/whisper-large-v3` para o formato do CTranslate2.
- Modelo original: o README de openai/whisper diz que código e pesos são MIT; a página
  <https://huggingface.co/openai/whisper-large-v3> declara `apache-2.0`. As duas licenças permitem
  uso comercial e redistribuição com os avisos.
- **Não verificado:** a página da Systran não traz o texto da licença nem uma linha de copyright
  própria. Quem redistribuir os pesos deve confirmar com o autor qual aviso incluir.

## cuBLAS da NVIDIA (proprietário, opcional, não incluído)

- `cuda.py` só baixa o pacote `nvidia-cublas-cu12` 12.9.2.10 quando o usuário pede. Sem ele, a
  transcrição roda na CPU.
- O PyPI declara `LicenseRef-NVIDIA-Proprietary`:
  <https://pypi.org/project/nvidia-cublas-cu12/12.9.2.10/>. O texto vem dentro do pacote e fica
  em `License.txt`, ao lado das bibliotecas instaladas.
- Não é MIT e não deve ser distribuído junto com o seu projeto sem conferir esse texto.
