# Extrator de tarefas (`task_extractor`)

Cole um e-mail, uma conversa ou um briefing bagunçado e receba uma lista de afazeres com
prioridade, prazo, responsável, detalhes e o trecho da mensagem de onde cada um saiu, além dos pontos
que vale confirmar. A lista vai para Markdown, CSV, JSON ou calendário (.ics).

- **IA:** DeepSeek Flash. **Extrair tarefas** só mostra o texto exato que sairia; quem envia é
  **Enviar agora**. Vão a mensagem e a data de referência. Senhas e chaves reconhecidas são sempre
  trocadas por marcadores; e-mail, CPF, telefone e outros dados pessoais também, a menos que você
  desmarque a caixa. Nomes e endereços não são reconhecidos. A mensagem é tratada como dado, não como
  instrução (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Entrada:** texto (até 120.000 caracteres). Acima de 12.000, vai em mais de um pedido.
- **Saída (`output_type`):** `tarefas`, `json`, `arquivo:md`, `arquivo:csv`, `arquivo:json`,
  `arquivo:ics`. A tabela é editável e só as linhas marcadas são copiadas ou exportadas.
- **CSV:** UTF-8 com BOM, separado por `;`; textos que pareçam fórmula recebem um apóstrofo.
- **Persistência:** nada é guardado; arquivos vão para a área temporária (use Salvar).
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `texto`, `formato` (só preenchem a tela).

## O que é conferido

A coluna **Conferir** diz, em palavras, o que não bateu. Nada do que a IA devolveu some calado.

- **Trecho:** é procurado na mensagem, sem ligar para espaços, maiúsculas e acentos, e o que aparece é
  o texto da mensagem, nunca o da IA. Se não está lá: "trecho não encontrado na mensagem". O trecho
  encontrado prova que a frase existe, não que a tarefa foi bem entendida.
- **Prazo:** "data inexistente", "prazo no passado" ou "prazo a confirmar" (não é uma data). Se a data
  não está escrita no trecho, foi a IA que calculou ("sexta"): aparece a data de referência usada e o
  dia da semana em que o prazo caiu, para você conferir.
- **Tarefa sem título**, prioridade desconhecida e dado mascarado que a IA alterou ficam marcados.
- **Texto longo:** o fim de cada parte volta no começo da seguinte. A tarefa que veio nas duas é
  juntada; na dúvida, ficam as duas, com aviso. Uma parte sem resposta, ou com a resposta cortada, deixa
  a lista marcada como incompleta, e dá para pedir só o que faltou. As novas entram no lugar delas, na
  ordem do texto; o que você editou, conferiu, desmarcou, excluiu ou criou fica como está.
- Acima de 1.000 tarefas, um aviso diz quantas ficaram de fora.

A ferramenta não sabe se a IA deixou de citar uma tarefa: compare com a mensagem.

## Calendário (.ics)

Cada tarefa com data vira um evento de dia inteiro, que não ocupa a agenda, sem alarme nem convidado.
O dia vale igual em qualquer fuso; o arquivo se declara do fuso de São Paulo. Tarefa sem data não
ganha uma: fica fora do arquivo, e a tela diz quais. O que ainda falta conferir vai na descrição.

Cada tarefa tem um identificador (`UID`) que não muda quando você edita título, prazo ou prioridade; a
cada mudança, `SEQUENCE` aumenta, e `DTSTAMP` traz a hora da exportação. Pela norma, é assim que se diz
"nova versão do mesmo evento". Nem todo calendário segue isso ao importar um arquivo: alguns criam outro
evento ou ignoram o arquivo. O que não é garantido: tarefa retirada daqui não é apagada de lá; e uma
extração nova, em que a contagem recomeça e a IA pode dar outro título, pode gerar eventos novos.

## Exemplo

Entrada: `Oi! Consegue revisar a documentação até sexta? E alguém precisa atualizar o logo.`

Saída (Markdown, aproximada):

```markdown
- [ ] Revisar a documentação (prioridade média; prazo: sexta)
  Trecho: “Consegue revisar a documentação até sexta?”
  Conferir: prazo a confirmar
- [ ] Atualizar o logo (prioridade baixa)
  Trecho: “alguém precisa atualizar o logo”
```

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json
from datetime import UTC, date, datetime

from featherbox_kit.ai import AIError, ChatResult, Usage
from task_extractor import ics, logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "tarefas": [
                {
                    "titulo": "Revisar a documentação",
                    "prioridade": "alta",
                    "prazo": "2026-01-09",
                    "trecho": "Revise a documentação até sexta.",
                },
                {"titulo": "Atualizar o logo", "prioridade": "baixa", "trecho": "troque a marca"},
            ],
            "duvidas": ["Qual logo?"],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    request = logic.prepare("Revise a documentação até sexta. E o logo?", date(2026, 1, 5))
    print(request.sending().text)  # o texto exato que será enviado
    try:
        result = await logic.extract(MinhaIA(), None, request)
    except (logic.TaskError, AIError) as error:
        print("A extração falhou:", error)
        return
    print(logic.to_markdown(result.tasks))
    print("A confirmar:", result.questions)
    assert [task.priority for task in result.tasks] == ["alta", "baixa"]
    assert logic.export(result.tasks, "csv").startswith(b"\xef\xbb\xbftarefa;prioridade")
    revisar, logo = result.tasks
    assert revisar.source == "Revise a documentação até sexta"
    assert "calculado a partir de 05/01/2026" in revisar.issues[0]
    assert logo.issues == ("trecho não encontrado na mensagem",)
    calendar, left_out = ics.to_ics(result.tasks, now=datetime.now(UTC))
    assert b"DTSTART;VALUE=DATE:20260109" in calendar and left_out == (logo,)
    print("Tokens:", result.usage.total_tokens)
    assert result.usage.total_tokens == 380


asyncio.run(main())
```

O segundo argumento de `prepare` é a data de referência dos prazos relativos; sem ele, vale a de hoje.
`personal=False` libera os dados pessoais, nunca as senhas. `extract` envia as mesmas mensagens que
`request.sending()` mostra. `logic.export(tarefas, "md" | "csv" | "json")` devolve os bytes do arquivo,
e `ics.to_ics(tarefas, now=...)`, os do calendário e as tarefas que ficaram fora.

Cada `Task` tem `source` (o trecho, só se foi encontrado), `span` (onde ele está) e `issues` (o que
conferir). Avisos gerais vêm em `result.warnings`. Se `result.missing` não estiver vazio, a lista está
incompleta: passe o mesmo dicionário em `received=` nas duas chamadas de `extract` e a segunda pede só
as partes que faltaram. Se a pessoa já mexeu na lista, `rows.start` e `rows.complete` põem as novas no
lugar sem tocar no que ela fez. Mude uma tarefa com `logic.edit`, que mantém `uid` e avança `revision`.

O segundo argumento de `extract` é o nome do modelo; `None` usa o padrão do cliente. Entrada vazia
ou grande demais levanta `TaskError` já em `prepare`, antes de qualquer envio. Uma resposta
fora do formato também levanta `TaskError`; falha de conexão, de chave ou do serviço levanta
`AIError`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A mensagem e a data saem
do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.extract(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m task_extractor.cli email.txt --formato csv --saida tarefas.csv
python -m task_extractor.cli - --hoje 2026-01-05 --uso --sim < email.txt
python -m task_extractor.cli email.txt --formato ics --saida tarefas.ics
python -m task_extractor.cli email.txt --ver-envio
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

A saída é igual à do arquivo gerado na tela; o que conferir, tokens e erros vão para o stderr.
`--ver-envio` mostra o que sairia, sem enviar nem precisar de chave; `--sem-mascara` libera os dados
pessoais. Com a lista incompleta, o que chegou é gerado e o código de saída é 1.
Sem nenhuma tarefa, nada é gerado e o código de saída é 1. `--modelo` troca o modelo. Um arquivo
existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m task_extractor.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/task_extractor
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
