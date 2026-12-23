# Baixar do YouTube (`youtube`)

Cole o link de um vídeo e baixe o vídeo (MP4) ou só o áudio (MP3).

- **Entrada:** link de `youtube.com` (vídeo, Shorts, live encerrada, YouTube Music) ou `youtu.be`.
  De um link com playlist, baixa só o vídeo.
- **Saída (`output_type`):** `arquivo:mp4` ou `arquivo:mp3`, salvo direto na pasta mostrada na
  tela (Downloads, ou a que você escolher). Não sobrescreve arquivos. Se a pasta falhar, o arquivo
  fica na Lixeira e o botão Salvar aparece.
- **Qualidade do vídeo:** melhor disponível ou até 1080p, 720p ou 480p. Na mesma resolução, prefere
  H.264 com AAC, que toca em qualquer programa. Acima de 1080p o YouTube costuma só ter VP9 ou AV1.
- **Parâmetros pré-configuráveis** (busca inteligente): `url`, `modo` (`video`/`audio`) e
  `qualidade`. Só preenchem a tela; o download começa no clique.

## Dependências

- Python (`requirements.txt`): yt-dlp (Unlicense) e yt-dlp-ejs (Unlicense, MIT e ISC).
- **ffmpeg** (programa externo): `winget install --id Gyan.FFmpeg -e`.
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

`run` bloqueia até terminar e grava `saida.mp4` ou `saida.mp3` na pasta; `outcome.name` é o nome
sugerido, com o título do vídeo. Passe `status=logic.Status()` para acompanhar e
`cancel=threading.Event()` para interromper. Falhas levantam `DownloadError`, com mensagem em
português.

Pela linha de comando:

```text
python -m youtube.cli "https://youtu.be/ID-DO-VIDEO" --audio --saida-pasta C:\musicas
python -m youtube.cli "https://youtu.be/ID-DO-VIDEO" --qualidade 720
```

Sem `--saida-pasta`, salva na pasta atual. Nunca troca um arquivo: se o nome existir, usa
"nome (2)". O caminho salvo sai na saída padrão e o andamento, no stderr. Códigos: 0 certo, 1 falha
ou cancelado, 2 uso errado.

A tela, com os requisitos dela instalados, abre com `python -m youtube.ui`. A pasta escolhida vale
até fechar; para lembrá-la, crie a tela com `StandaloneContext("youtube", data=JsonData(arquivo))`.
