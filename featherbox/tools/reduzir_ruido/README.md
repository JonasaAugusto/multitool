# Reduzir ruído

Reduz o ruído de fala em áudio ou vídeo, neste computador. O original nunca é alterado, a imagem do
vídeo é copiada sem recodificar e o som volta em sincronia.

**Ajuda mais quando o ruído é forte. Pode alterar a voz, e numa gravação que já está boa pode piorar
o som. Ouça um trecho antes de salvar.**

Precisa do ffmpeg, que é um programa à parte: `winget install --id Gyan.FFmpeg -e`.

## Métodos

| | Para voz (`modelo`, padrão) | Rápido (`rapido`) |
|---|---|---|
| Como | modelo DPDFNet, em outro processo | filtro do ffmpeg |
| Download | 10 MB, uma vez e só por clique | nenhum |
| Serve para | fala com ruído forte ou variado | só chiado leve e constante em fala clara |
| Cuidado | **pode estragar música** e alterar a voz | não substitui o modelo: em ventilador e vozes ao fundo, não ajudou |

O modelo é da Ceva, sob a licença Apache-2.0, e vem de
[Ceva-IP/DPDFNet](https://huggingface.co/Ceva-IP/DPDFNet). A revisão e o SHA-256 são fixos, e um download
interrompido continua de onde parou. Veja [LICENCAS.md](LICENCAS.md).

## Na tela

1. Escolha o arquivo e o método. Num vídeo com mais de uma faixa de som, escolha a faixa: só ela é tratada
   e vai para o resultado.
2. **Preparar trecho** trata só 15 segundos. **Ouvir original** e **Ouvir tratado** alternam no mesmo
   ponto. Ouvir pela tela só funciona no Windows.
3. Ajuste a **intensidade**: 0 é o som original e 100 é só o tratado. O padrão é 75.
4. **Tratar arquivo inteiro** e, depois, **Salvar**. Mudar a intensidade e salvar de novo não repete o
   tratamento.

- **Saída (`output_type`):** `arquivo:wav`, `arquivo:mp3` ou `arquivo:mp4`, entre outros. O vídeo sai no
  formato do original, ou em MKV; o áudio, no formato do original, em WAV ou em M4A.
- **Parâmetro pré-configurável:** `intensidade`, de 0 a 100, que só move o controle.
- **Privacidade:** a gravação não sai do computador, e nem o caminho nem o nome vão para o log. O som em
  tratamento fica numa pasta temporária, apagada ao trocar de arquivo, cancelar ou fechar. Ele não é
  comprimido: reserve espaço no disco para gravações longas.

## O que foi medido

Num computador de 12 threads, só no processador e com outros programas abertos. São tempos aproximados;
a tela só estima o que falta depois de medir o próprio arquivo.

| Caso, com o modelo | Tempo |
|---|---|
| 10 s, um canal | 3,4 s |
| 1 hora, estéreo | 19 min e 48 s |

- **Sincronia:** o som voltou ao vídeo com até 1 ms de desvio, em MP4, MOV, MKV, TS e WebM.
- **Qualidade:** só com voz sintética em português e ruído gerado. O modelo ajudou muito com ruído forte e
  piorou a fala que já estava boa. A intensidade de 75 foi melhor que a de 100 com ruído médio e fraco.
- **Não medido:** gravações reais e a opinião de quem ouve. Por isso, ouça um trecho antes de salvar.

## Linha de comando

```
python -m reduzir_ruido.cli --baixar-modelo
python -m reduzir_ruido.cli aula.mp4 --trecho 1:20 --saida ouvir.wav
python -m reduzir_ruido.cli aula.mp4 --saida aula-tratada.mp4
```

A segunda linha trata só 15 segundos, para ouvir antes. A terceira trata o arquivo inteiro.

- `--metodo modelo` (padrão): feito para voz; pode estragar música. O modelo tem 10 MB e só é baixado
  com `--baixar-modelo`.
- `--metodo rapido`: não baixa nada. Só para chiado leve e constante em fala clara; não substitui o
  modelo.
- `--intensidade`: de 0 (som original) a 100 (só o tratado). O padrão é 75. Use 100 só com ruído muito
  forte e constante.
- `--faixa`: com mais de uma faixa de som, só a escolhida é tratada e vai para o resultado.

Limites: 3 horas e 8 canais por arquivo.

## Usar em outro projeto

`dsp.enhance` passa o som por qualquer modelo que trate um quadro de cada vez e devolve o mesmo número de
amostras, na mesma posição. Aqui, um passo falso que só devolve o próprio quadro:

```python
import numpy as np

from reduzir_ruido import dsp

sound = np.random.default_rng(1).uniform(-0.5, 0.5, 100_001).astype(np.float32)
position, output = 0, []


def read(count):
    global position
    position += count
    return sound[position - count : position]


def step(frame, state):
    return frame, state


dsp.enhance(read, output.append, sound.size, step, np.zeros(1, np.float32), lambda _done: None)
assert sum(piece.size for piece in output) == sound.size
```

Do arquivo ao arquivo, com o modelo já baixado:

```text
import tempfile
from pathlib import Path

from featherbox_kit.files import saving_to
from reduzir_ruido import logic

if __name__ == "__main__":  # obrigatório: o modelo roda em outro processo
    with tempfile.TemporaryDirectory() as folder:
        audio = logic.extract(Path("aula.mp4"), Path(folder))
        treated = logic.clean(audio, Path(folder))
        with saving_to(Path("aula-tratada.mp4")) as partial:
            logic.export(audio, treated, logic.DEFAULT_STRENGTH, partial)
```

As três funções bloqueiam e aceitam `cancel=threading.Event()` e `status=logic.Status()`, com a etapa e o
andamento. Para ouvir antes, use `extract(..., start=, seconds=)` e `mix_sample`.

A tela, com os requisitos dela instalados, abre com `python -m reduzir_ruido.ui`.
