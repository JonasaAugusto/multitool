# Extrator de tarefas (`task_extractor`)

Cole um e-mail, uma conversa ou um briefing bagunçado e receba uma lista de afazeres com
prioridade, prazo, responsável e detalhes, além dos pontos que vale confirmar.

- **IA:** DeepSeek Flash. A mensagem só é enviada ao clicar em **Extrair tarefas** e sai do
  computador (junto com a data de hoje, para resolver prazos relativos). É tratada como dado, não
  como instrução (isso reduz, mas não elimina, o risco de injeção de prompt).
- **Entrada:** texto (até 30.000 caracteres).
- **Saída (`output_type`):** `tarefas`, `json`, `arquivo:md`, `arquivo:csv`, `arquivo:json`. A
  tabela é editável e só as linhas marcadas são copiadas ou exportadas.
- **CSV:** UTF-8 com BOM, separado por `;`; textos que pareçam fórmula recebem um apóstrofo.
- **Persistência:** nada é guardado; arquivos vão para a área temporária (use Salvar).
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `texto`, `formato` (só preenchem a tela).

## Exemplo

Entrada: `Oi! Consegue revisar a documentação até sexta? E alguém precisa atualizar o logo.`

Saída (Markdown, aproximada):

```markdown
- [ ] Revisar a documentação (prioridade média; prazo: sexta)
- [ ] Atualizar o logo (prioridade baixa)
```

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json
from datetime import date

from featherbox_kit.ai import AIError, ChatResult, Usage
from task_extractor import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "tarefas": [
                {"titulo": "Revisar a documentação", "prioridade": "alta", "prazo": "2026-01-09"},
                {"titulo": "Atualizar o logo", "prioridade": "baixa"},
            ],
            "duvidas": ["Qual logo?"],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    text, today = "Revise a documentação até sexta. E o logo?", date(2026, 1, 5)
    messages = logic.build_messages(text, today)
    try:
        result = await logic.extract(MinhaIA(), None, messages, text, today)
    except (logic.TaskError, AIError) as error:
        print("A extração falhou:", error)
        return
    print(logic.to_markdown(result.tasks))
    print("A confirmar:", result.questions)
    assert [task.priority for task in result.tasks] == ["alta", "baixa"]
    assert logic.export(result.tasks, "csv").startswith(b"\xef\xbb\xbftarefa;prioridade")
    print("Tokens:", result.usage.total_tokens)
    assert result.usage.total_tokens == 380


asyncio.run(main())
```

O segundo argumento de `build_messages` é a data usada para calcular prazos relativos; sem ele, vale
a de hoje. `logic.export(tarefas, "md" | "csv" | "json")` devolve os bytes do arquivo.

O segundo argumento de `extract` é o nome do modelo; `None` usa o padrão do cliente. Entrada vazia
ou grande demais levanta `TaskError` já em `build_messages`, antes de qualquer envio. Uma resposta
fora do formato também levanta `TaskError`; falha de conexão, de chave ou do serviço levanta
`AIError`.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A mensagem e a data saem
do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.extract(client, None, messages, text, today)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m task_extractor.cli email.txt --formato csv --saida tarefas.csv
python -m task_extractor.cli - --hoje 2026-01-05 --uso < email.txt
```

A saída é igual à do arquivo gerado na tela; pontos a confirmar, tokens e erros vão para o stderr.
Sem nenhuma tarefa, nada é gerado e o código de saída é 1. `--modelo` troca o modelo. Um arquivo
existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m task_extractor.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/task_extractor
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
