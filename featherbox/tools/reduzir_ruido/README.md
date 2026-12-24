# Reduzir ruído

Reduz o ruído de fala em áudio ou vídeo, neste computador. O original nunca é alterado, a imagem do
vídeo é copiada sem recodificar e o som volta em sincronia.

**Ajuda mais quando o ruído é forte. Pode alterar a voz, e numa gravação que já está boa pode piorar
o som. Ouça um trecho antes de salvar.**

Precisa do ffmpeg instalado: `winget install --id Gyan.FFmpeg -e`.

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
