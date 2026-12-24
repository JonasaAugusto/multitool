# Licenças do fundo e do recorte no assunto

O código desta pasta é do Featherbox (MIT). Os modelos abaixo não o acompanham: cada um só é baixado
quando o usuário pede, e o SHA-256 é conferido ao baixar e de novo antes de cada uso.

## Modelos: U²-Net e U²-Net-p (Apache-2.0, segundo o autor)

- Autores: Xuebin Qin e outros. Repositório: <https://github.com/xuebinqin/U-2-Net>, sob a
  Apache-2.0. Texto da licença: <https://www.apache.org/licenses/LICENSE-2.0>.
- O autor declara que códigos e modelos seguem a licença do repositório:
  <https://github.com/xuebinqin/U-2-Net/issues/208>.

| Opção | Arquivo | Bytes | SHA-256 |
|---|---|---|---|
| rapido | `u2netp.onnx` | 4.574.861 | `309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8` |
| melhor | `u2net.onnx` | 175.997.641 | `8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491` |

## Conversão para ONNX: rembg

Os arquivos vêm do projeto <https://github.com/danielgatis/rembg> (MIT), na versão
[`v0.0.0`](https://github.com/danielgatis/rembg/releases/tag/v0.0.0). O rembg aponta o repositório do
autor como fonte.

## Fotos de treino: DUTS

Na mesma resposta, o autor recomenda conferir também a licença do conjunto de treino, o
[DUTS](http://saliencydetection.net/duts/). A página dele não indica uma licença e reserva os direitos
sobre as anotações. Se isso restringe o uso do modelo, sobretudo o comercial, é uma dúvida em aberto:
quem for usar ou redistribuir deve avaliar.

**Não verificado:** se os pesos convertidos são iguais aos originais do autor.
