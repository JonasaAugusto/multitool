# Transcrição de áudio (`transcricao`)

Transcreve áudio ou vídeo com o Whisper **large-v3**, no próprio computador. Nenhum conteúdo é
enviado para a internet.

- **Entrada:** áudio (mp3, wav, flac, ogg, opus, m4a, aac, wma, aiff, amr) ou vídeo (mp4, mkv,
  avi, mov, webm, wmv, flv, m4v, mpg, ts, 3gp); idioma (ou detecção automática); transcrever ou
  traduzir para inglês; GPU ou CPU.
- **Saída (`output_type`):** `texto`, `arquivo:txt`, `arquivo:srt`, `arquivo:vtt` (vai para a área
  temporária; use Salvar).
- **Parâmetros pré-configuráveis:** `idioma`, `formato`, `tarefa`.

## Dependências

- Python, em `requirements.txt`: `ctranslate2` (MIT), `tokenizers` (Apache-2.0), `numpy` (BSD).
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

## Reuso fora do app

```python
from featherbox.tools.transcricao import logic

# chame sob `if __name__ == "__main__":` (usa multiprocessing)
result = logic.transcribe(audio, pasta_do_modelo, ffmpeg="ffmpeg", device="cpu")
print(logic.to_srt(result.segments))
```

## Testes

`pytest featherbox/tools/transcricao` não usa o modelo nem a internet. Para o teste com o modelo
real, defina `FEATHERBOX_TEST_WHISPER_MODEL` (pasta do modelo) e `FEATHERBOX_TEST_WHISPER_AUDIO`.
