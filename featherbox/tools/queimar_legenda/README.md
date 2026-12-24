# Queimar legenda no vídeo (`queimar_legenda`)

Desenha a legenda na imagem do vídeo, neste computador, e mostra antes, num quadro do próprio vídeo, como
ela vai ficar. Os originais nunca são alterados.

- **Entrada:** vídeo em MP4, MOV, MKV, WebM, TS, AVI e outros que o ffmpeg abre; legenda em `.srt`, `.vtt`,
  `.ass` ou `.ssa`, de até 5 MB e 20.000 falas, em UTF-8, UTF-16 ou Windows-1252 (reconhecido sozinho).
- **Saída (`output_type`):** `arquivo:mp4` ou `arquivo:mkv`, direto no destino escolhido. Se a gravação for
  cancelada ou falhar, nada fica na pasta.
- **Parâmetro pré-configurável:** `posicao`, `base` ou `topo`.
- **Dependências:** nenhuma em Python. Precisa do ffmpeg e do ffprobe, programas externos, numa versão com o
  libass, que é quem desenha as letras. Instale com `winget install --id Gyan.FFmpeg -e`.
- **Privacidade:** nada sai do computador, e nem caminho, nem nome de arquivo, nem texto da legenda vão para
  o log.

Não tem a legenda ainda? Uma transcrição de áudio que exporte SRT ou VTT serve de origem.

## O que muda no vídeo

- **A legenda passa a fazer parte da imagem:** não dá para desligar nem corrigir depois. Guarde o original.
- **A imagem é recodificada** em H.264, em três qualidades (alta, média e baixa): demora e perde um pouco. O
  som é copiado sem perda quando o formato aceita; se não, vira AAC, com aviso.
- **As outras faixas de legenda ficam de fora**, com aviso. Metadados, como título e local, são mantidos.
- Vídeo HDR sai com as cores mudadas, com aviso.

## Letra, tamanho e posição

- O tamanho é uma porcentagem do **lado menor da imagem**: a altura num vídeo deitado, a largura num em pé.
- **Palavra mais larga que a imagem** (endereço, vídeo em pé, letra grande): só naquela fala, a letra diminui
  até 70% do tamanho e, se não bastar, a palavra é quebrada em mais de uma linha. O aviso sai já na prévia.
- **Legenda ASS ou SSA** mantém os estilos dela, a menos que você peça os seus. Nela, palavra larga demais não
  é ajustada: há só um aviso, aproximado, e ela pode sair cortada. Confira na prévia.
  Fontes e imagens embutidas nunca são usadas, por segurança.
- **Em SRT e VTT** valem itálico, negrito, sublinhado e, no SRT, a cor. Do VTT se perdem posição, cores,
  estilos e nome de quem fala; do SRT, posições e efeitos escritos no texto. Há aviso.

## Fontes e licenças

A **Noto Sans Regular** acompanha a ferramenta, sob a SIL Open Font License 1.1 (`fontes/OFL.txt` e
`LICENCAS.md`). As demais da lista são as instaladas neste computador: não são copiadas, e vale a licença de
quem as fornece. Se a fonte pedida não existe ou não tem alguma letra, outra entra no lugar, com aviso.

## Limites

- Só a Noto Sans Regular acompanha: negrito e itálico dela são simulados.
- Em vídeo de ponto não quadrado, como o de DVD, a letra sai esticada junto com a imagem.
- O aviso de fonte trocada compara nomes e pode aparecer à toa numa fonte de nome interno diferente.
- A prévia mostra uma fala por vez; os avisos de palavra larga valem para a legenda inteira.
- A leitura da legenda não tem porcentagem, e cancelá-la só descarta o resultado.

## Usar em outro projeto

Ler e conferir a legenda não precisa do ffmpeg:

```python
import tempfile
from pathlib import Path

from queimar_legenda import logic

with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / "aula.srt"
    path.write_text(
        "1\n00:00:01,000 --> 00:00:02,500\nOlá, você!\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\nAté amanhã.\n",
        encoding="cp1252",
    )
    subtitle = logic.read_subtitle(path)

assert len(subtitle.cues) == 2
assert subtitle.cues[0] == (1.0, 2.5)
assert subtitle.encoding == "Windows-1252" and "Até amanhã." in subtitle.text
```

Com o ffmpeg instalado, prévia e gravação:

```text
from featherbox_kit.files import saving_to

tools = logic.check_support()
style = logic.Style(size=6, position="base")
image, notes = logic.preview(Path("aula.mp4"), subtitle, style, 1.5, work_folder, tools=tools)
with saving_to(Path("aula legendada.mp4")) as partial:
    result = logic.burn(Path("aula.mp4"), subtitle, style, partial, work_folder, tools=tools)
```

`work_folder` é uma pasta temporária sua. As funções bloqueiam e aceitam `cancel=threading.Event()`; `burn`
também recebe `status=logic.Status()`, com a etapa e o andamento. Erros esperados são `logic.BurnError`.

Pela linha de comando:

```text
python -m queimar_legenda.cli aula.mp4 aula.srt --previa 0:12 --saida previa.png
python -m queimar_legenda.cli aula.mp4 aula.srt --saida "aula legendada.mp4"
python -m queimar_legenda.cli aula.mp4 aula.ass --usar-meu-estilo --fonte Arial --tamanho 7 --saida a.mkv
```

A tela, com os requisitos dela instalados, abre com `python -m queimar_legenda.ui`.
