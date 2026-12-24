# Licenças do simulador de entrevista

O código desta pasta é do Featherbox (MIT). Os modelos abaixo servem só à resposta falada. Não
acompanham o código: são baixados só a pedido, e o SHA-256 é conferido.

## Detector de voz: Silero VAD 6.2.3 (MIT)

- Autor: Silero Team, <https://github.com/snakers4/silero-vad>.
- Arquivo `silero_vad_16k_op15.onnx`, cerca de 1,3 MB, na revisão fixa
  `5cd7945676eb32225748052e2e6a0580e4686a08`.
- Licença: <https://github.com/snakers4/silero-vad/blob/5cd7945676eb32225748052e2e6a0580e4686a08/LICENSE>.

## Transcrição: Systran/faster-whisper-large-v3 (MIT)

- Origem: <https://huggingface.co/Systran/faster-whisper-large-v3>, cerca de 2,9 GB, na revisão fixa
  `edaa852ec7e145841d8ffdb056a99866b5f0a478`. É a conversão de `openai/whisper-large-v3` para o
  formato do CTranslate2, a mesma que as outras ferramentas de transcrição usam.

A licença do algoritmo, a do modelo original, a das bibliotecas da NVIDIA (opcionais) e o que não
foi possível verificar estão em `featherbox_kit/transcription/LICENCAS.md`, que acompanha o motor.
