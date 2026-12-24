# Baixar do YouTube (`youtube`)

Cole o link de um vídeo e baixe o vídeo (MP4), só o áudio (MP3) ou só o som, no formato original,
para transcrever.

- **Entrada:** link de `youtube.com` (vídeo, Shorts, live encerrada, YouTube Music) ou `youtu.be`.
  De um link com playlist, baixa só o vídeo.
- **Saída (`output_type`):** `arquivo:mp4` ou `arquivo:mp3`, salvo direto na pasta mostrada na
  tela (Downloads, ou a que você escolher). Não sobrescreve arquivos. Se a pasta falhar, o arquivo
  fica na Lixeira e o botão Salvar aparece.
- **Qualidade do vídeo:** melhor disponível ou até 1080p, 720p ou 480p. Na mesma resolução, prefere
  H.264 com AAC, que toca em qualquer programa. Acima de 1080p o YouTube costuma só ter VP9 ou AV1.
- **Parâmetros pré-configuráveis** (busca inteligente): `url`, `modo` (`video`/`audio`) e
  `qualidade`. Só preenchem a tela; o download começa no clique.

## Transcrever o áudio

Se houver uma ferramenta de transcrição que receba áudio, aparecem dois botões:

- **Transcrever o áudio**, ao lado de Baixar: baixa só o som e abre a outra tela com ele já
  escolhido. Nada é salvo na sua pasta.
- **Transcrever este arquivo**, no resultado: envia o vídeo ou o MP3 que você já baixou, sem baixar
  de novo.

A transcrição só começa quando você clicar na outra tela. Se ela estiver ocupada ou tiver um texto
não salvo, o motivo aparece aqui e o arquivo continua no resultado, com "Tentar de novo". Se você
sair desta tela durante o download, o som espera no resultado em vez de trocar de tela sozinho.
Sem ferramenta que receba áudio, os botões não aparecem.

**O som original** vem como o YouTube o guarda, sem converter nem perder qualidade. Costuma ser
`m4a` ou `webm`; também são aceitos `opus`, `ogg`, `mp3`, `aac`, `ts`, `mkv` e `mp4` (este, com
imagem, quando não há som separado). O limite é de 5 horas, conferido antes de baixar.

**O que acontece com o arquivo:** o som baixado para transcrever fica na área temporária da
ferramenta. No Featherbox, vai para a Lixeira até expirar; fora dele, some ao fechar a janela. Ele
também é apagado quando a outra tela aceita o arquivo seguinte. O que você salvou na sua pasta
nunca é apagado.

## Dependências

- Python (`requirements.txt`): yt-dlp (Unlicense) e yt-dlp-ejs (Unlicense, MIT e ISC).
- **ffmpeg** (programa externo): `winget install --id Gyan.FFmpeg -e`. O som original usa também o
  ffprobe, que vem junto.
- **Deno ou Node.js** (programa externo): o YouTube exige executar JavaScript para liberar os
  formatos. `winget install --id DenoLand.Deno -e`.

## Privacidade

Acessa o YouTube direto do seu computador, sem conta, cookies nem histórico.

## Limitações

- Não baixa vídeo privado, com restrição de idade, só para membros, protegido por DRM ou ao vivo.
- O YouTube muda com frequência. Se os downloads passarem a falhar, atualize o yt-dlp em
  `requirements.txt`. No Featherbox, mude também `scripts/lock.ps1` e rode `scripts/lock.ps1` e
  `scripts/setup.ps1`.
- O cancelamento não interrompe a junção final feita pelo ffmpeg, que dura poucos segundos.
- Baixe apenas o que é seu ou o que você tem permissão de usar.

## Usar em outro projeto

A lógica não usa Qt. Este exemplo confere um link e mostra as opções, sem baixar nada:

```python
from pathlib import Path

from youtube import logic

link = logic.parse_url("https://youtu.be/abcDEF_-123?si=rastreador")
assert link == "https://www.youtube.com/watch?v=abcDEF_-123"
choices = logic.options(logic.Job(link, logic.VIDEO, "720"), Path("saida"), "ffmpeg", {})
assert choices["format_sort"][0] == "res:720"
print(link, logic.QUALITIES)
```

Para baixar, com o ffmpeg instalado:

```text
outcome = logic.run(logic.Job(link, logic.AUDIO), Path("pasta-que-existe"))
print(outcome.path, logic.describe(outcome))
```

Com `logic.SOUND` no lugar de `logic.AUDIO`, vem o som original.

`run` bloqueia até terminar e grava `saida.mp4`, `saida.mp3` ou, no som original, `saida` com a
extensão real; `outcome.name` é o nome sugerido, com o título do vídeo. Passe `status=logic.Status()` para acompanhar e
`cancel=threading.Event()` para interromper. Falhas levantam `DownloadError`, com mensagem em
português.

Pela linha de comando:

```text
python -m youtube.cli "https://youtu.be/ID-DO-VIDEO" --audio --saida-pasta C:\musicas
python -m youtube.cli "https://youtu.be/ID-DO-VIDEO" --qualidade 720
python -m youtube.cli "https://youtu.be/ID-DO-VIDEO" --som-original --saida-pasta C:\sons
```

Sem `--saida-pasta`, salva na pasta atual. Nunca troca um arquivo: se o nome existir, usa
"nome (2)". O caminho salvo sai na saída padrão e o andamento, no stderr. Códigos: 0 certo, 1 falha
ou cancelado, 2 uso errado.

A tela, com os requisitos dela instalados, abre com `python -m youtube.ui`. A pasta escolhida vale
até fechar; para lembrá-la, crie a tela com `StandaloneContext("youtube", data=JsonData(arquivo))`.

Para a tela enviar o som ao seu projeto, defina `on_file`; sem ele, os botões de transcrever não
aparecem:

```text
from featherbox_kit.handoff import FileOffer, HandoffError
from featherbox_kit.qt.host import StandaloneContext, run_page
from youtube.ui import YoutubePage


def receive(offer: FileOffer) -> None:
    if busy():  # função do seu projeto
        raise HandoffError("Espere o trabalho atual terminar.")  # a tela mostra esta mensagem
    transcribe_later(offer.path, offer.name)


context = StandaloneContext("youtube")
context.on_file = receive
run_page(YoutubePage, context)
```

O arquivo pode ser apagado quando você aceitar outro ou quando a janela fechar: recuse enquanto
estiver usando o atual ou faça uma cópia.

Pela linha de comando, a sequência é baixar o som e passá-lo a uma ferramenta de transcrição. O
segundo comando depende de qual você usa:

```text
python -m youtube.cli "https://youtu.be/ID-DO-VIDEO" --som-original --saida-pasta C:\sons
sua-ferramenta-de-transcricao "C:\sons\Título do vídeo.m4a"
```
