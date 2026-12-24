# Ata de reunião (`ata_reuniao`)

Transforma a gravação de uma reunião em falas com horário e, depois que você as revisa, numa ata:
decisões, tarefas e pendências, cada uma com a fala e o horário de onde saiu. Também lê uma
transcrição pronta (TXT, SRT ou VTT).

- **Entrada:** áudio ou vídeo de até 4 horas, ou uma transcrição em texto.
- **Transcrição:** uma fala por linha, como `[00:12:05] texto` ou `[00:12:05 | Ana] texto`.
- **Ata:** Markdown ou texto, com resumo por parte, decisões, tarefas, pendências e uma seção para o
  que a IA afirmou sem prova.

## O que fica no computador e o que sai

O áudio nunca é enviado: a transcrição roda aqui mesmo, num processo separado, e não cria arquivo
de áudio nenhum. A gravação só é lida. A internet só é usada para baixar o modelo, uma vez, e só
quando você pede.

**Para fazer a ata, a transcrição sai do computador:** ela é enviada à DeepSeek, só quando você manda.
E-mails, CPFs, telefones, senhas e outros formatos reconhecidos vão como marcadores e voltam na ata;
nomes, endereços por extenso e o assunto da conversa vão como estão. A tela mostra o texto exato
antes, e só o botão "Enviar agora" envia; na linha de comando, só a sua
resposta à pergunta, feita depois de mostrar o mesmo texto.

O **resumo único** é outro pedido, com prévia própria, só com os itens que têm trecho.

## Na tela

1. Escolha a gravação ou a transcrição, ou cole o texto. Só a gravação precisa do modelo.
2. Revise o texto. Sem marcar "Revisei a transcrição", nada pode ser enviado; editar desmarca. Se o
   texto sugere nomes ("Ana: ..."), eles só valem como autores depois que você confirma.
3. "Fazer a ata" mostra o que vai sair. Se uma parte falhar, há um botão só para ela.
4. Escolha um item para ver a fala, o horário e o trecho destacado. Você pode corrigir texto,
   responsável e prazo, ou excluir o item. O corrigido leva "editado por você" e mantém o trecho.
5. Copie ou salve em Markdown ou texto.

**O que fica guardado:** a transcrição (a cada 15 segundos, enquanto é feita), a sua revisão, as
respostas pagas e as correções vão para `ctx.data`, sem máscara, para uma queda não custar o trabalho.
No Featherbox esse lugar é cifrado e entra no backup. Fora dele, o padrão é a memória, que se perde
ao fechar, e a tela diz isso; `JsonData` grava em arquivo, sem cifra. Só uma reunião fica guardada: ao
abrir a tela ela é oferecida, e "Apagar esta reunião" a remove. Depois de uma queda, a transcrição volta
marcada como incompleta: ela não continua do ponto em que parou.

## Antes de gravar

Avise todos os participantes e peça o consentimento deles antes de gravar, de transcrever e de
enviar a transcrição a um serviço de IA. A transcrição contém o que as pessoas disseram: guarde-a e compartilhe-a com o mesmo cuidado que a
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
  minuto foi. Não há retomada: transcrever de novo recomeça do início. Pela linha de comando, se o
  programa for encerrado à força, ou o computador desligar, o que ainda não foi salvo se perde.

## O que a ata garante, e o que não

- Cada item precisa de um trecho literal, procurado no código. Achado, ele aparece com o horário; se
  não, o item vai para "Sem trecho que comprove", marcado como "não conferido". Nada some.
- **O trecho prova que aquilo foi dito, não que virou decisão.** "Vamos pensar em contratar" pode
  voltar como "decidido contratar". Palavras de dúvida e negação, e número, nome ou data que só
  existem na redação da IA, geram avisos, mas a lista não pega tudo. Leia o trecho.
- Responsável só aparece se o nome foi dito nas falas citadas, ou se a pessoa, marcada no arquivo ou
  confirmada por você, assumiu a tarefa. O código não sabe se o nome citado é mesmo o de quem fará.
- Prazo fica como foi dito: "sexta" não vira data.
- O que a IA deixou de registrar não é percebido, e o resumo de cada parte não tem prova: só os
  números dele são conferidos.
- Uma fala que tente dar ordens à IA vai isolada como dado. Isso reduz o risco, não o elimina.
- Reunião longa vai em partes de até 30.000 caracteres. Se uma falha, a ata começa com "ATA
  INCOMPLETA" e o intervalo que falta.
- Se a própria transcrição parou no meio, o texto salvo começa com "# Aviso: Transcrição incompleta",
  e a ata feita dele repete o aviso. Não apague essa linha: sem ela, a ata parece inteira.

## Usar em outro projeto

Este exemplo usa uma IA de mentira, sem rede nem chave. Para valer, passe um cliente com o mesmo
método `chat`, como o `DeepSeekClient` de `featherbox_kit.deepseek`:

```python
import asyncio
import json

from ata_reuniao import export, minutes, transcript
from featherbox_kit.ai import ChatResult


class FakeAI:
    async def chat(self, messages, **options):
        item = {"tipo": "tarefa", "texto": "Mandar o contrato", "responsavel": "João"}
        item |= {"prazo": "sexta", "fala": 2, "trecho": "o João manda o contrato até sexta"}
        return ChatResult(json.dumps({"resumo": "Contrato.", "itens": [item]}))


talk = transcript.parse("[00:00:01] Bom dia.\n[00:12:05] Então o João manda o contrato até sexta.")
request = minutes.prepare(talk)
print(minutes.preview(request).text)  # exatamente o que seria enviado
result = asyncio.run(minutes.extract(FakeAI(), None, request))
print(export.to_markdown(result, request.transcript))
assert result.complete and result.items[0].proven and result.items[0].owner == "João"
```

`extract` guarda cada resposta em `request`. Depois de erro ou cancelamento, `minutes.assemble(request)`
monta a ata parcial, e chamar `extract` de novo com o mesmo `request` só pede o que falta.
`minutes.dump` e `minutes.load` levam as respostas a um arquivo e de volta.

`edits` guarda as correções do usuário à parte da resposta da IA, `overview` escreve o resumo único,
e `saved.Drafts(data)` guarda e recupera a reunião em qualquer `featherbox_kit.data.DataStore`.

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
python -m ata_reuniao.cli reuniao.txt --ver-envio
python -m ata_reuniao.cli reuniao.txt --andamento reuniao.json --saida ata.md
python -m ata_reuniao.cli reuniao.mp4 --revisado reuniao.txt --saida ata.md
```

De uma gravação, a ata só é feita com `--revisado`, que aponta o texto já conferido por você; sem
isso, o comando transcreve, explica e não envia nada.

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script, nada sai sem `--sim`, que dispensa a prévia e
a pergunta. `--ver-envio` só mostra.

A chave é lida de `DEEPSEEK_API_KEY`.

`--andamento` guarda cada resposta assim que chega: se o comando parar, repeti-lo só pede o que falta.
O arquivo contém o que foi dito, sem máscara nem cifra; apague-o depois. Ele só serve enquanto a
transcrição não mudar. Use `--confirmar-pessoas` se "Ana: ..." no começo das falas diz quem falou.

O texto sai na saída padrão ou em `--saida`; andamento e avisos, no stderr. Códigos: 0 certo, 1
falha, transcrição ou ata incompleta (o que foi feito é gravado), 2 uso errado. Ctrl+C também entrega o
que já estava pronto.

## Testes

As licenças do modelo e do motor estão em `LICENCAS.md`.

`pytest featherbox/tools/ata_reuniao` não usa o modelo nem a internet. O modelo e a IA são de mentira; os
testes que leem áudio geram o arquivo na hora e são pulados sem o ffmpeg.
