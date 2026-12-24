# Licenças da redução de ruído

O código desta pasta é do Featherbox (MIT). Ele segue o algoritmo e usa os pesos abaixo. Fontes
conferidas em 23/12/2026.

## Algoritmo: ceva-ip/DPDFNet (Apache-2.0)

- `dsp.py` foi escrito a partir da descrição do processamento: janela Vorbis de 960 amostras, passo
  de 480 e compensação do atraso de 1.920 amostras. `worker.py` monta o estado inicial com os
  metadados do modelo. Nenhum trecho do código original foi copiado.
- Referência: `onnx_model/infer_dpdfnet_onnx.py`, no commit
  [`9bd9844a`](https://github.com/ceva-ip/DPDFNet/blob/9bd9844a227bb6aa57e55588d8d0e961fcff1c46/onnx_model/infer_dpdfnet_onnx.py).
- Licença completa: <https://github.com/ceva-ip/DPDFNet/blob/main/LICENSE>, igual à de
  <https://www.apache.org/licenses/LICENSE-2.0>.
- Artigo, de Rika, Sapir e Gus: <https://arxiv.org/abs/2512.16420>.

## Pesos do modelo: Ceva-IP/DPDFNet (Apache-2.0)

- Não acompanham o código: são baixados só a pedido, cerca de 10 MB.
- Origem: <https://huggingface.co/Ceva-IP/DPDFNet>, arquivo `onnx/dpdfnet2_48khz_hr.onnx`, revisão
  fixa `dd6818d00f50c836fed43a6243ebe49116de5964`. A ficha do modelo declara `apache-2.0`.
- O SHA-256 é conferido ao baixar e de novo antes de cada uso.

## Aviso de copyright

O arquivo `LICENSE` do autor traz a linha do modelo da licença sem preencher:

```text
Copyright [yyyy] [name of copyright owner]

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

**Não verificado:** quem é o dono do copyright e o ano. O repositório é da conta da Ceva e, no commit
acima, não tem arquivo `NOTICE`. Quem redistribuir os pesos deve incluir o texto da licença e
confirmar com o autor qual aviso usar.
