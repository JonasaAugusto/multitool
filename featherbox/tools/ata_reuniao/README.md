# Ata de reunião (`ata_reuniao`)

Transforma a gravação de uma reunião em falas com horário, prontas para revisar. Também lê uma
transcrição pronta (TXT, SRT ou VTT). A ata em si ainda não está aqui; por enquanto a saída é a
transcrição.

- **Entrada:** áudio ou vídeo de até 4 horas, ou uma transcrição em texto.
- **Saída:** uma fala por linha, como `[00:12:05] texto` ou `[00:12:05 | Ana] texto`.

## O que fica no computador

O áudio nunca é enviado: a transcrição roda aqui mesmo, num processo separado, e não cria arquivo
de áudio nenhum. A gravação só é lida. A internet só é usada para baixar o modelo, uma vez, e só
quando você pede.

## Antes de gravar

Avise todos os participantes e peça o consentimento deles antes de gravar e de transcrever. A
transcrição contém o que as pessoas disseram: guarde-a e compartilhe-a com o mesmo cuidado que a
gravação.

## Dependências

- Para ler e editar transcrição pronta, só a biblioteca padrão.
- Para transcrever: `requirements.txt` e o **ffmpeg** (programa externo:
  `winget install --id Gyan.FFmpeg -e`).
- **Modelo:** Whisper large-v3 (`Systran/faster-whisper-large-v3`, licença MIT), cerca de 2,9 GB. É
  o mesmo da ferramenta de transcrição: se ela já o baixou, nada é baixado de novo. Remover o
  modelo afeta todas as ferramentas que o usam.
- Com uma GPU NVIDIA e as bibliotecas dela já instaladas, a GPU é usada; sem isso, ou se ela
  falhar, a CPU assume, bem mais devagar.

## Limites da transcrição

- **Revise sempre.** O modelo erra nomes, números e siglas e, em trecho sem fala, pode inventar
  frases. Há aviso quando a mesma frase se repete cinco vezes seguidas e quando há mais de 60
  segundos sem fala, mas a invenção que não se repete passa sem aviso.
- O áudio não diz quem falou: nenhuma fala vem com nome.
- O áudio inteiro fica na memória: cerca de 230 MB por hora, e perto do dobro durante a leitura,
  além do que o modelo ocupa. Acima de 4 horas, divida a gravação.
- É demorado, principalmente sem GPU.
- Se a transcrição for cancelada ou falhar no meio, o que já saiu é entregue, com o aviso de até que
  minuto foi. Não há retomada: transcrever de novo recomeça do início. Se o próprio programa for
  encerrado à força, ou o computador desligar, o que ainda não foi salvo se perde.

## Usar em outro projeto

A leitura e a edição não usam rede, modelo nem Qt:

```python
from ata_reuniao import transcript

original = transcript.parse("[00:00:01] Bom dia.\n[00:01:30] Vamos fecar o prazo.", "reuniao.txt")
text = transcript.to_editable(original).replace("fecar", "fechar")
edited = transcript.from_editable(text, original)  # com o original, os tempos exatos voltam
assert edited.lines[1].text == "Vamos fechar o prazo." and edited.lines[1].start == 90
```

Para transcrever são precisos o ffmpeg e o modelo:

```text
from pathlib import Path

from ata_reuniao import audio, transcript

if __name__ == "__main__":  # obrigatório: a transcrição roda em outro processo
    result = audio.transcribe("reuniao.mp4", Path("modelos"))  # pasta que contém large-v3/
    print(result.complete, *result.transcript.warnings, sep="\n")
    print(transcript.to_editable(result.transcript))
```

`transcribe` bloqueia até terminar. Passe `status=audio.Status()` para acompanhar e
`cancel=threading.Event()` para interromper. Falhas levantam `AudioError`, com mensagem pronta para
mostrar; `ModelMissing` é a falta do modelo. Depois da primeira fala, falha ou cancelamento devolve
um resultado com `complete=False`.

Pela linha de comando:

```text
python -m ata_reuniao.cli --baixar-modelo
python -m ata_reuniao.cli reuniao.mp4 --so-transcricao --saida reuniao.txt
python -m ata_reuniao.cli legenda.vtt --so-transcricao
```

O texto sai na saída padrão ou em `--saida`; andamento e avisos, no stderr. Códigos: 0 certo, 1
falha ou transcrição incompleta (o que foi feito é gravado), 2 uso errado. Ctrl+C também entrega o
que já estava pronto.

## Testes

`pytest featherbox/tools/ata_reuniao` não usa o modelo nem a internet. O modelo é de mentira; os
testes que leem áudio geram o arquivo na hora e são pulados sem o ffmpeg.
