# Simulador de entrevista (`interview_simulator`)

Entrevista em formato de chat sobre qualquer tema (emprego, banca de projeto, idioma…): uma
pergunta por vez, feedback e notas a cada resposta e avaliação final.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD). A
  resposta falada usa `numpy` (BSD), `onnxruntime` (MIT) e o motor de transcrição do kit
  (`ctranslate2`, MIT), além de dois modelos baixados só a pedido (veja `LICENCAS.md`).
- **Entrada:** tema, contexto (opcional) e suas respostas, escritas ou faladas.
- **Saída (`output_type`):** `texto` (conversa copiável)
- **IA:** DeepSeek, modelo Pro (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `tema`, `contexto`. Preencher parâmetros nunca envia nada.
- **Notas:** de 0 a 10 em clareza, conteúdo, exemplos e objetividade, com motivo e o trecho da
  resposta que justifica cada uma. **São opinião da IA: servem para treinar e não preveem
  contratação nem aprovação.**
- **Privacidade:** iniciar, responder e encerrar mostram antes o texto exato do envio; nada sai sem o
  clique em "Enviar agora". Cada envio leva tema, contexto e a conversa até ali. E-mail, CPF, telefone
  e outros dados reconhecidos, além de senhas e chaves, vão mascarados; nomes e endereços não são
  reconhecidos. A conversa fica só na memória, a não ser que você mande guardar.
- **Entrevistas guardadas:** só com "Guardar esta entrevista", que começa desmarcada em cada uma. Se
  você parar no meio, fica o que já foi respondido, como incompleta. A tela lista, abre como texto e
  apaga, uma ou todas, com confirmação. Apagar não alcança cópias de segurança já feitas.
- **Injeção de prompt:** o que você cola e o que a IA já disse vão delimitados, como dado e não como
  instrução. Isso reduz, mas não elimina, o risco: uma resposta que pede nota alta ainda pode render
  uma avaliação generosa. A resposta da IA é validada e exibida como texto puro.
- **Limites:** 4.000 caracteres por resposta e 30 respostas por entrevista.

### Responder falando

Opcional e só no Windows. Sem microfone ou sem os modelos, a entrevista escrita funciona igual.

1. Em "Modelos de voz", baixe o detector de voz (cerca de 1 MB) e o Whisper (cerca de 2,9 GB, o mesmo
   das outras ferramentas que transcrevem). Baixar não liga o microfone.
2. Clique em "Responder falando". A faixa "Microfone ligado" aparece antes de o aparelho abrir e só
   some depois que ele desliga. No Featherbox, o aviso fica também no menu lateral.
3. A gravação termina no botão, após o silêncio escolhido (4 s de início; de 2 a 10 s, ou nunca) ou em
   5 minutos. O silêncio só conta depois que você começou a falar.
4. O texto entra no fim da resposta e a prévia abre. Corrija o que for preciso: isso fecha a prévia, e
   "Enviar resposta" a abre de novo. "Gravar de novo" troca só o último trecho falado.

- **O que é gravado, onde e por quanto tempo:** só o som entre o clique e o fim da gravação, só na
  memória. Ele é apagado quando vira texto. Se a transcrição falhar, fica na memória para "Transcrever
  de novo", até você descartar, gravar outra vez, enviar a resposta, encerrar ou fechar. Nenhum arquivo
  de som é criado, e o som nunca é enviado: à DeepSeek vai só o texto que a prévia mostrou.
- **Quando desliga sozinho:** ao trocar de ferramenta, minimizar ou fechar a janela, começar outra
  entrevista ou dar erro. Trocar de ferramenta e minimizar aproveitam o que já foi dito. Se o Windows
  não confirmar o desligamento, a tela avisa que o microfone pode continuar ligado.
- **Tosse, espirro e teclado:** só conta como fala a voz com mais de 80% de certeza por pelo menos
  0,2 s seguidos. A regra veio de uma amostra pequena: 48 sons curtos e 4 falas de voz sintética. A
  tosse mais longa ficou em 0,13 s, e o "Sim." mais curto, em 0,32 s. Voz baixa pode não ser
  reconhecida, e outra pessoa falando perto conta como fala: confira o texto.
- **Espera:** a transcrição pode demorar, principalmente sem placa de vídeo NVIDIA.

### Como as notas são conferidas

A conferência é feita no código, não pela IA:

- Nota que falta, fora de 0 a 10, em texto ou quebrada (7,5) é recusada: o critério fica "sem nota",
  com aviso. Nada é completado nem arredondado. Critério repetido ou inventado é ignorado, com aviso.
- A média é calculada aqui, só com as notas de trecho conferido. Ela diz quantos critérios contaram e
  quantas notas ficaram fora.
- O trecho citado é procurado na sua resposta. Se não estiver lá, se for curto demais (menos de 12
  letras e números) ou se a IA não citar nenhum, a nota aparece como "não conferida" e fica fora da
  média. Achar o trecho prova que você disse aquilo, não que a nota é justa.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from featherbox_kit.data import MemoryData
from interview_simulator import history, logic


def notas(trecho):
    return [
        {"criterio": nome, "nota": nota, "motivo": "Foi direto.", "trecho": trecho}
        for nome, nota in (("clareza", 8), ("conteudo", 7), ("exemplos", 11), ("objetividade", 6))
    ]


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        trecho = "Reduz o consumo dos laboratórios"
        if messages[-1]["content"].startswith("Encerramento"):
            reply = {"resumo": "Bom começo.", "pontos_fortes": ["clareza"], "melhorias": []}
            reply["notas"] = notas("Ganhei um prêmio nacional")  # o candidato não disse isso
        elif len(messages) == 2:
            reply = {"feedback": "", "pergunta": "Qual problema o trabalho resolve?"}
        else:
            reply = {"feedback": "Cite dados.", "pergunta": "Como você mediu o resultado?"}
            reply["notas"] = notas(trecho)
        return ChatResult(json.dumps(reply), usage=Usage(200, 40, 240))


async def main():
    client = MinhaIA()
    interview = logic.Interview("Banca de TCC", "Trabalho sobre economia de energia")
    try:
        first = await interview.start(client, None)
        turn = await interview.answer(client, None, "Reduz o consumo dos laboratórios.")
        summary = await interview.finish(client, None)
    except (logic.InputError, AIError) as error:
        print("A entrevista parou:", error)
        return
    print(first.question, turn.feedback, turn.question, sep="\n")
    print(logic.render_scores(turn.scores))
    print(logic.render_summary(summary))
    assert turn.feedback == "Cite dados." and interview.finished
    assert summary.strengths == ("clareza",)
    assert summary.usage.total_tokens == 240  # tokens só desta chamada
    assert turn.scores[0].value == 8 and turn.scores[0].quote_ok
    assert turn.scores[2].value is None  # 11 está fora da escala: recusada, com aviso
    assert str(logic.average(turn.scores)) == "7.0"  # 8, 7 e 6
    assert not summary.scores[0].quote_ok  # citou o que não foi dito

    data = MemoryData()  # some ao fechar; nada é guardado sem chamar save
    saved_id = history.save(data, logic.to_record(interview, summary))
    assert history.saved(data)[0][1].theme == "Banca de TCC"
    history.remove(data, saved_id)
    assert history.saved(data) == []


asyncio.run(main())
```

O segundo argumento de cada chamada é o nome do modelo; `None` usa o padrão do cliente. Tema vazio,
resposta grande demais e chamada fora de hora levantam `InputError`, antes de qualquer envio. Uma
resposta fora do formato levanta `ResponseError`, que é um `AIError`, como as falhas de conexão, de
chave e do serviço. Se uma chamada falha, o histórico não muda: repita-a com a mesma resposta.

Os avisos sobre as notas estão em `turn.warnings` e `summary.warnings`: mostre-os. Para ver um envio
antes de fazê-lo, use `start_request()`, `answer_request(resposta)` e `finish_request()`: as
mensagens são as mesmas que a chamada enviará. `Interview(..., personal=False)` envia os dados
pessoais sem máscara; senhas e chaves continuam mascaradas.

`history` aceita qualquer `DataStore` do kit. O registro tem tema, data, perguntas, respostas, notas
e avaliação; nunca o contexto, embora uma pergunta da IA possa repetir algo dele. `JsonData` grava
em um arquivo **não cifrado**. `saved` ignora registros de outra versão ou alterados, sem apagá-los;
`unreadable` diz quantos são e `clear` apaga todos, inclusive esses.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O tema, o contexto e as
respostas saem do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
first = await interview.start(client, "deepseek-v4-pro")
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m interview_simulator.cli "Vaga de suporte" --contexto vaga.txt --modelo deepseek-v4-pro
python -m interview_simulator.cli "Banca de TCC" --saida conversa.txt --uso
python -m interview_simulator.cli "Vaga de suporte" --contexto vaga.txt --ver-envio
python -m interview_simulator.cli "Vaga de suporte" --guardar --dados entrevistas.json
python -m interview_simulator.cli --historico --dados entrevistas.json
python -m interview_simulator.cli --apagar-historico --dados entrevistas.json
```

- Cada linha digitada é uma resposta. `/fim`, ou o fim da entrada, encerra e pede a avaliação; sem
  nenhuma resposta, não há avaliação e o código de saída é 1.
- Se um envio falha, a resposta fica guardada: Enter a envia de novo; outro texto a substitui.
- Com `--saida`, a conversa aparece no stderr e o arquivo é gravado no fim, mesmo se a avaliação
  falhar. Um arquivo existente só é trocado com `--substituir`.
- `--ver-envio` mostra o primeiro pedido, já mascarado, e sai sem enviar nem exigir chave.
- Antes de cada envio (o começo, cada resposta e a avaliação), o comando mostra no terminal o texto exato,
  já mascarado, e só envia se você responder `s`. Do segundo em diante, mostra só o que é novo: vão junto
  as instruções, o tema, o contexto e a conversa até ali. Com `n`, a resposta não sai e pode ser trocada.
- Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem `--sim`, que
  dispensa a prévia e a pergunta.
- Só `--guardar` guarda a entrevista, também se ela parar no meio (fica como incompleta). O arquivo
  de `--dados` não é cifrado. `--apagar-historico` apaga todas sem perguntar.
- Sem `--modelo`, vale o padrão do cliente (Flash); o app usa o Pro. A tela avulsa também usa o
  padrão. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m interview_simulator.ui`. Aberta assim,
as entrevistas guardadas somem ao fechar a janela. Para mantê-las, crie a tela com
`StandaloneContext("interview_simulator", ai=cliente, data=JsonData("entrevistas.json"))`; o arquivo
não é cifrado. O encerramento precisa chamar `page.shutdown()`, como faz `run_page`: é ali que uma
entrevista interrompida é guardada.

A voz também funciona sem a tela. `voice_session.VoiceSession(aparelho).run(detector, on_level)` grava
e devolve a resposta com o microfone já fechado; `voice.transcribe_answer` a transforma em texto. Ligue
`session.stop` ao cancelar e ao fechar: é ele que desliga o microfone. Mostre que está gravando antes de
chamar `run`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/interview_simulator
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
O microfone, o detector e a transcrição também são falsos: nenhum teste liga o microfone.
