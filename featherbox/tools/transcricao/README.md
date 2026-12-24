# Transcrição de áudio (`transcricao`)

Transcreve áudio ou vídeo com o Whisper **large-v3**, no próprio computador. Nenhum conteúdo é
enviado para a internet.

- **Entrada:** áudio (mp3, wav, flac, ogg, opus, m4a, aac, wma, aiff, amr) ou vídeo (mp4, mkv,
  avi, mov, webm, wmv, flv, m4v, mpg, ts, 3gp); idioma (ou detecção automática); transcrever ou
  traduzir para inglês; GPU ou CPU.
- **Saída (`output_type`):** `texto`, `arquivo:txt`, `arquivo:srt`, `arquivo:vtt` (vai para a área
  temporária; use Salvar).
- **Parâmetros pré-configuráveis:** `idioma`, `formato`, `tarefa`.

## Receber áudio de outra ferramenta

Outra ferramenta pode abrir esta tela com um arquivo já escolhido. Nada começa sozinho: confira as
opções e clique em Transcrever. O arquivo só é lido, nunca movido nem apagado. A tela recusa, e diz
o motivo, se houver uma transcrição em andamento, um texto ainda não salvo (salve ou descarte) ou
um formato que ela não lê.

## Dependências

- Python, em `requirements.txt`: `ctranslate2` (MIT), `tokenizers` (Apache-2.0), `numpy` (BSD)
  e `httpx` (BSD), este só para baixar o modelo.
- **ffmpeg** (programa externo, não acompanha o app): `winget install --id Gyan.FFmpeg -e`.
- **Modelo:** `Systran/faster-whisper-large-v3` (MIT), cerca de 2,9 GB. Só é baixado quando você
  clica em "Baixar modelo", com revisão e SHA-256 fixos, e retoma se for interrompido. Fica em
  `ctx.models_dir` (fora do git e do backup). Se o mesmo modelo já estiver no cache padrão do
  Hugging Face, ele é usado (somente leitura) e nada é baixado.

## GPU NVIDIA (opcional)

**A ferramenta funciona sem nenhum componente da NVIDIA, usando a CPU** (várias vezes mais lenta).

Para usar a GPU é preciso o cuBLAS (CUDA 12), software **proprietário da NVIDIA**, sob a licença
dela. Ele não é dependência do projeto, não está em `requirements.txt` e não deve ser incluído no
executável distribuído. Só é instalado por ação do usuário, de uma destas formas:

1. Na tela, "Instalar bibliotecas NVIDIA": mostra o aviso de licença e, após a confirmação, baixa o
   pacote oficial `nvidia-cublas-cu12==12.9.2.10` do PyPI (cerca de 530 MB, SHA-256 fixo), extrai
   só `cublas64_12.dll`, `cublasLt64_12.dll` e a licença para `ctx.models_dir/cuda` e apaga o
   pacote. "Remover bibliotecas NVIDIA" desfaz.
2. Em ambiente de desenvolvimento, por conta própria:
   `uv pip install --python .venv\Scripts\python.exe nvidia-cublas-cu12==12.9.2.10`.
3. Ter o CUDA Toolkit 12 instalado, com `cublas64_12.dll` no `PATH`.

Memória livre na GPU: a partir de ~6 GB usa `float16`; a partir de ~3,6 GB, `int8_float16`; abaixo
disso o modo automático usa a CPU. Se a GPU falhar no modo automático, a CPU assume.

## Empacotamento

O wheel do `ctranslate2` traz `ctranslate2/cudnn64_9.dll` (NVIDIA cuDNN, proprietária). Ela não é
necessária aqui, nem na CPU nem na GPU, e o `packaging/featherbox.spec` a exclui do executável.

## Como funciona

A transcrição roda num processo separado, então RAM e VRAM voltam ao sistema ao terminar. O áudio é
decodificado pelo ffmpeg direto para a memória (sem arquivos intermediários) e processado em
janelas de 30 s com o algoritmo do Whisper original; pausas longas são puladas. Como em qualquer
Whisper, revise o resultado: o modelo pode errar nomes e, em áudio ruidoso, inventar trechos.

## Usar em outro projeto

A lógica não usa Qt e nenhum áudio sai do computador. Este exemplo converte trechos prontos em
legenda, sem modelo e sem internet:

```python
from transcricao import logic

segments = [(0.0, 1.8, "Bom dia, pessoal."), (2.1, 4.5, "Vamos começar a reunião.")]
print(logic.render(segments, "srt"))
```

Para transcrever de verdade são precisos o ffmpeg e o modelo (veja os comandos abaixo):

```text
from pathlib import Path

from featherbox_kit.programs import find_program
from featherbox_kit.transcription import model
from transcricao import logic

if __name__ == "__main__":  # obrigatório: a transcrição roda em outro processo
    folder, _ = model.locate(logic.default_models_dir())  # None se ainda não foi baixado
    result = logic.transcribe(
        Path("reuniao.mp3"), folder, ffmpeg=find_program("ffmpeg"), language="pt"
    )
    print(logic.to_text(result.segments))
```

`transcribe` bloqueia até terminar. Passe `status=logic.Status()` para acompanhar e
`cancel=threading.Event()` para interromper. Falhas levantam `TranscriptionError`, com mensagem em
português. O motor aceita outros modelos Whisper no formato do CTranslate2: basta passar a pasta.
Se o modelo não for da família large-v3, ela precisa ter o `preprocessor_config.json` dele.

Pela linha de comando:

```text
python -m transcricao.cli --baixar-modelo
python -m transcricao.cli reuniao.mp3 --idioma pt --formato srt --saida reuniao.srt
```

O modelo (cerca de 2,9 GB, licença MIT) só é baixado com `--baixar-modelo`. Sem `--modelos`, a
pasta é a do Featherbox (`%LOCALAPPDATA%\Featherbox\models\transcricao`), se existir, ou
`%LOCALAPPDATA%\transcricao\modelos`; o cache do Hugging Face também é consultado. O andamento sai
no stderr e o texto, na saída padrão. Códigos: 0 certo, 1 falha, 2 uso errado, 130 interrompido.

A tela, com os requisitos dela instalados, abre com `python -m transcricao.ui`.

Para entregar um arquivo à tela já aberta, chame `receive_file`:

```text
from featherbox_kit.handoff import FileOffer, HandoffError

try:
    page.receive_file(FileOffer("audio", Path(r"C:\audios\saida.m4a"), "Reunião de abril.m4a"))
except HandoffError as error:
    print(error)  # mensagem pronta para mostrar
```

O caminho precisa ser completo. O nome aparece na tela e dá nome ao texto; pode ser diferente do
nome do arquivo. O arquivo precisa existir até a transcrição terminar.

## Testes

`pytest featherbox/tools/transcricao tests/test_kit_transcricao.py` não usa o modelo nem a
internet. Os testes do motor estão no segundo, junto do código em `featherbox_kit/transcription`.
Para o teste com o modelo real, defina `FEATHERBOX_TEST_WHISPER_MODEL` (pasta do modelo) e
`FEATHERBOX_TEST_WHISPER_AUDIO`.
