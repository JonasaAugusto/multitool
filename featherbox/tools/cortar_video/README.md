# Cortar vídeo (`cortar_video`)

Tira um trecho de um vídeo, neste computador, e mostra antes onde o corte cai de verdade. O original
nunca é alterado.

Um **quadro-chave** é uma imagem completa, da qual as seguintes dependem: sem recodificar, um vídeo só
pode começar num deles, e eles costumam vir a cada poucos segundos.

| Modo | Onde começa | Qualidade e tempo |
|---|---|---|
| Quadro-chave anterior (padrão) | no pedido ou um pouco antes: **o que está entre os dois continua no vídeo** | idêntica ao original, rápido |
| Quadro-chave seguinte | no pedido ou um pouco depois: o que está entre os dois fica de fora | idêntica ao original, rápido |
| Corte exato | no instante pedido | recodifica em MP4: demora mais e perde um pouco |

Se o corte serve para tirar algo do vídeo, use o quadro-chave seguinte ou o corte exato, e confira a
imagem do primeiro quadro na tela.

- **Entrada:** MP4, M4V, MOV, MKV, WebM, TS, MTS e M2TS. AVI, FLV, WMV, MPG e 3GP só com o corte exato.
- **Saída (`output_type`):** `arquivo:mp4` ou `arquivo:mkv`; sem recodificar, o formato é o do original.
  Vai direto para o destino escolhido, sem cópia temporária.
- **Conferência:** sem recodificar, cada pedaço de imagem e som da saída é comparado com o original. Se
  houver algo de fora do trecho, nada é salvo.
- **Parâmetros pré-configuráveis:** `inicio` e `fim`, que só preenchem os campos.
- **Dependências:** nenhuma em Python. Precisa do ffmpeg e do ffprobe, programas externos que você
  instala com `winget install --id Gyan.FFmpeg -e`.
- **Privacidade:** nada sai do computador, e nem o caminho nem o nome do arquivo vão para o log.

## Placa de vídeo no corte exato (opcional)

O corte exato recodifica, e isso pode ser feito na placa de vídeo: marque **Codificar na placa de vídeo**
na tela, ou use `--exato --placa-de-video`. A opção nasce desligada, não fica guardada e não muda nada nos
cortes sem recodificar. Sem ela, o comando do ffmpeg é o mesmo de sempre, com o libx264.

- **Só fica disponível se a placa funcionar de verdade:** a ferramenta codifica alguns quadros de teste com
  o ffmpeg do computador (NVIDIA, depois Intel, depois AMD). Sem placa, sem driver ou em sessão remota, a
  opção aparece desabilitada, com a explicação; na linha de comando, sai um aviso e o corte é feito no
  processador.
- **É mais rápido e o arquivo sai maior.** A qualidade pedida à placa foi escolhida por medida, para a
  imagem ficar igual ou melhor que a do processador.
- **Se a placa falhar**, ou se o que ela gravou não passar na conferência do corte, o trecho é refeito
  inteiro no processador, com aviso. Nunca fica um arquivo pela metade.

Medido numa RTX 4060 Ti com o ffmpeg 8.1.2, cortando 10 s de vídeos de 1080p pela linha de comando
inteira, com o computador em uso. SSIM contra o mesmo trecho do original:

| Vídeo | Processador | Placa de vídeo | Tempo | Tamanho |
|---|---|---|---|---|
| limpo | 4,9 s, 11,3 MB, 0,9983 | 3,0 s, 17,8 MB, 0,9993 | 1,6 vez mais rápido | +58% |
| com movimento e ruído | 18,8 s, 55,1 MB, 0,9407 | 5,1 s, 88,1 MB, 0,9515 | 3,7 vezes | +60% |

Em placas Intel e AMD os parâmetros não foram medidos: são mais conservadores, e o arquivo pode sair
ainda maior.

## O que fica e o que sai

- **Ficam os metadados do arquivo**, como título, local da gravação (GPS) e código de tempo. A tela avisa
  quando há local gravado. Para tirar, passe o corte por um limpador de metadados.
- **Saem** as faixas de dados (como a de GPS de drones e câmeras), os anexos, a capa, os capítulos e as
  outras faixas de vídeo. No corte exato, as legendas também.

## Limites

- A imagem nunca passa do fim pedido, mas pode parar alguns quadros antes. O som para até 60 ms antes em
  AAC, e um pouco mais em outros formatos.
- A legenda que começou antes do corte some; a que começa dentro pode durar além do fim.
- Em MOV do iPhone, o local fica num campo próprio da Apple, que o ffmpeg não copia: a tela avisa mesmo
  assim.
- O aviso de local só olha os metadados. Algumas câmeras gravam a posição dentro da própria imagem, e isso
  não é detectado nem retirado.
- O corte exato muda as cores de vídeo HDR e não passa pela conferência por conteúdo.
- Arquivo grande é lido por inteiro ao abrir, e de novo até o fim do trecho no corte e na conferência.

## Usar em outro projeto

`logic.open_source` lê o vídeo, `logic.plan` diz onde o corte cai e `logic.cut` grava. O plano não
precisa do ffmpeg nem do arquivo, só da lista de quadros-chave:

```python
from pathlib import Path

from cortar_video import logic
from featherbox_kit.media import Info, Stream

track = Stream(
    index=0,
    kind="video",
    codec="h264",
    start=0.0,
    width=1280,
    height=720,
    rotation=0,
    pix_fmt="yuv420p",
    hdr=False,
    attached_pic=False,
    channels=0,
    sample_rate=0,
    language="",
)
info = Info(Path("aula.mp4"), "mov,mp4", start=0.0, duration=20.0, size=1_000_000, streams=(track,))
source = logic.Source(info, keyframes=(0.0, 5.0, 10.0, 15.0), copy_problem="")

plan = logic.plan(source, 7, 12)
assert (plan.start, plan.end) == (5.0, 12)
assert "continua no vídeo" in plan.notes[0]
assert logic.plan(source, 7, 12, snap="seguinte").start == 10.0
assert logic.plan(source, 7, 12, exact=True).start == 7
```

Com o ffmpeg instalado:

```text
from featherbox_kit.files import saving_to

source = logic.open_source(Path("aula.mp4"))
plan = logic.plan(source, 80, 125)
with saving_to(Path("trecho.mp4")) as partial:
    result = logic.cut(source, plan, partial)
```

As funções bloqueiam e aceitam `cancel=threading.Event()`; `cut` também recebe `status=logic.Status()`,
com a etapa e o andamento, e `gpu=True`, que no corte exato usa a placa de vídeo (os avisos ficam em
`result.notes`). `logic.preview` devolve um quadro em PNG.

Pela linha de comando:

```text
python -m cortar_video.cli aula.mp4 --inicio 1:20 --fim 2:05 --simular
python -m cortar_video.cli aula.mp4 --inicio 1:20 --fim 2:05 --saida trecho.mp4
python -m cortar_video.cli aula.mp4 --inicio 1:20 --fim 2:05 --exato --saida trecho.mp4
python -m cortar_video.cli aula.mp4 --inicio 1:20 --fim 2:05 --exato --placa-de-video --saida trecho.mp4
```

A tela, com os requisitos dela instalados, abre com `python -m cortar_video.ui`.
