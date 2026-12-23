# Print com anotações (`captura_tela`)

Captura a tela, anota e esconde dados antes de compartilhar. Tudo no computador, sem internet.

- **Captura (só na tela da ferramenta):** uma região, um monitor ou todas as telas, com espera de 0, 3,
  5 ou 10 segundos. A janela se esconde antes da captura e volta em seguida, também em erro ou
  cancelamento. O cursor do mouse não sai na imagem.
- **Região:** arraste sobre a imagem congelada. Enter confirma; Esc ou botão direito cancela. Se a
  seleção não responder ao teclado, clique nela uma vez.
- **Abrir imagem:** PNG, JPEG, WebP, BMP, GIF (primeiro quadro) e TIFF, até 100 MB e 100 milhões de
  pixels. O arquivo aberto nunca é alterado.
- **Anotações:** seta, retângulo, elipse, texto, tarja e recorte, com cor, espessura e tamanho da letra.
  Ctrl+Z desfaz e Ctrl+Y refaz, inclusive o recorte. O botão direito desiste de um arrasto.
- **Saída (`output_type`):** `arquivo:png` e `arquivo:jpg`, ou a área de transferência.
- **Dependências:** `Pillow` (MIT-CMU), em `requirements.txt`. A captura usa o PySide6 da tela.

## A tarja

A tarja é uma cor cheia que substitui os pixels: o que estava embaixo não existe no arquivo salvo, que
também sai sem metadados nem camadas. **Não há desfoque nem mosaico, de propósito:** os dois guardam
restos do original, e há programas que recuperam o texto a partir deles.

A tarja cobre só aquela área da imagem. Confira se o mesmo dado não aparece em outro lugar do print,
como o título da janela, a barra de endereço, outra aba ou uma notificação. Se a tarja não alcançar a
imagem, a tela avisa e pergunta de novo antes de copiar ou salvar.

## Privacidade

- Nada é capturado sem clique, e não há atalho global.
- A captura fica só na memória. Ela vai para o disco apenas quando você salva, já achatada e direto no
  destino; a imagem sem as anotações nunca é gravada.
- O que você copia pode ficar no histórico da área de transferência do Windows (Win+V) e, com a
  sincronização ligada, ir para outros aparelhos.

## Limites

- Vídeo protegido e programas que bloqueiam a captura saem pretos. A tela avisa quando a imagem inteira
  vem preta, mas não quando é só um pedaço.
- A região fica dentro de um monitor. Para pegar dois, use "Todas as telas" e recorte.
- **Monitor em 125%, 150% ou outra escala:** a imagem sai em pixels físicos, sem perda, e por isso é
  maior que o tamanho aparente. Monitores de escalas diferentes são juntados pela posição física. Se as
  posições não baterem com as do Windows, "Todas as telas" é recusada; capture um monitor por vez.
  Fora do Windows, é sempre recusada quando há mais de um monitor.
- O perfil de cor da imagem aberta é descartado: fotos em Display P3, por exemplo, mudam um pouco de tom.
- A linha de comando só anota imagens prontas; não captura.
- Sem Segoe UI, Arial ou DejaVu Sans instaladas, o texto usa a fonte do Pillow, que não tem acentos.

## Usar em outro projeto

A lógica recebe e devolve imagens do Pillow, sem Qt. As coordenadas são pixels da imagem.

```python
from PIL import Image

from captura_tela import logic, render

shot = Image.new("RGB", (200, 100), "white")
shot.paste((200, 30, 40), (20, 20, 80, 40))  # o dado a esconder

history = logic.History()
history.add(logic.Redaction(logic.Rect(15, 15, 70, 30)))
history.add(logic.Arrow(180, 90, 100, 50))
result = render.render(shot, history.items)

assert result.getpixel((50, 30)) == (0, 0, 0)
assert shot.getpixel((50, 30)) == (200, 30, 40)  # a original não muda
assert render.encode(result, "png").startswith(b"\x89PNG")

history.undo()  # tira a seta e mantém a tarja
assert len(history.items) == 1
```

`logic.physical_rect` converte uma seleção feita numa tela com escala nos pixels da imagem, e
`logic.compose` junta monitores. `render.load` abre um arquivo e `render.crop` recorta. Erro esperado
vira `logic.CaptureError`, com mensagem em português. `render` desenha só o que cai dentro da imagem:
uma tarja fora dela não cobre nada e não gera erro, então confira com `Rect.clipped`.

Pela linha de comando:

```text
python -m captura_tela.cli anotar print.png --tarja 15,15,70,30 --saida pronto.png
python -m captura_tela.cli anotar --help
```

Um arquivo existente só é trocado com `--substituir`, e a imagem de entrada nunca é a saída.

A tela, com os requisitos dela instalados, abre com `python -m captura_tela.ui`.
