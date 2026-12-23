# Snippets (`snippets`)

Biblioteca de comandos e trechos com busca, cópia e um terminal embutido (Windows PowerShell ou
cmd). Nada vem pré-cadastrado.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** título, tipo (PowerShell, cmd ou só texto), etiquetas, descrição e conteúdo
  (no Featherbox, guardados cifrados via `ctx.data` e incluídos no backup).
- **Saída (`output_type`):** `texto` (cópia e saída do terminal; não gera arquivo).
- **Parâmetros pré-configuráveis:** `busca`.

## Como um comando é executado

1. Só pelo botão **Revisar e rodar**. Abrir a tela, buscar, selecionar, receber parâmetros ou
   restaurar um backup nunca executa nada.
2. O comando é preparado (quebras de linha normalizadas, linhas vazias nas pontas removidas) e
   recusado se tiver caractere invisível ou que se disfarce (inversão de direção, largura zero,
   espaço especial) ou se passar de 8.000 caracteres.
3. O texto vai à DeepSeek (modelo pro) para uma avaliação de risco. **O comando inteiro sai do
   computador**: não deixe senhas ou chaves nele.
4. Um modal mostra o aviso, o comando exato, a forma de chamada e a pasta (a do usuário). Enter,
   Esc e fechar a janela negam. Sem chave, com erro ou com resposta fora do formato, o modal diz
   que **não houve revisão** e exige marcar uma caixa; risco alto também exige.
   Trocar de tela durante a revisão a cancela.
5. A mesma string revisada é a executada, mesmo que o editor mude nesse intervalo:

| Tipo | Chamada |
|---|---|
| PowerShell | `powershell.exe -NoLogo -NoProfile -NonInteractive -Command <preâmbulo><comando>` |
| cmd, uma linha | `cmd.exe /d /v:on /s /c "<preâmbulo>cmd.exe /d /s /c "!FEATHERBOX_CMD!""` |
| cmd, várias linhas | arquivo `.cmd` temporário em UTF-8 (apagado ao terminar); em `for` use `%%i` |

### Preâmbulo de codificação

Para os acentos não dependerem do idioma do Windows (a página 437, do Windows em inglês, não tem
"ã"), um texto fixo antecede o comando e põe em UTF-8 apenas o console oculto daquela execução. A
página de código do computador não muda, o texto do comando não é alterado e o modal mostra o
preâmbulo na forma de chamada.

| Tipo | Preâmbulo |
|---|---|
| PowerShell | `[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); ` |
| cmd, uma linha | `"C:\Windows\System32\chcp.com" 65001>nul& ` |
| cmd, várias linhas | `"C:\Windows\System32\chcp.com" 65001>nul&& ` (antes do caminho do arquivo) |

- No cmd de uma linha são dois processos porque o cmd não relê a página de código no meio da
  linha. O comando vai, sem alteração, na variável de ambiente `FEATHERBOX_CMD`; o cmd externo só a
  expande depois de analisar a própria linha, então não interpreta o texto.
- No PowerShell ele é omitido se o comando começa por `using`, `param` ou `[CmdletBinding`, que
  precisam vir primeiro; nesse caso a saída usa a página de código do sistema.
- No cmd, os programas chamados herdam a página 65001, e redirecionar para arquivo (`>`) grava em
  UTF-8.

O aviso da IA pode errar e não bloqueia nada: a decisão é sua.

## Limites do terminal

- Sem entrada de teclado: comandos que fazem perguntas precisam de opções que as dispensem.
- Sem elevação de administrador e sem perfil do PowerShell.
- Cada execução é um processo novo (um `cd` não vale para a próxima).
- **Parar** (ou sair do app) encerra o comando e o que ele abriu. Programas abertos por um comando
  que terminou sozinho continuam abertos.
- A saída guarda as últimas 5.000 linhas e não é salva.

## Por que não usa `run_program` do kit

`featherbox_kit.programs.run_program` recusa `.bat` e `.cmd` e só aceita lista de argumentos, e está
certo para programas comuns. Aqui o texto é um comando de terminal escrito pela pessoa: `runner.py`
abre o PowerShell ou o `cmd.exe` pelo caminho completo do System32, com a linha de comando montada
por ele, saída ao vivo e um Job Object que encerra tudo o que o comando abriu. O `.cmd` temporário é
argumento do `cmd.exe`. É uma exceção desta ferramenta, sempre depois da aprovação; não a copie para
outros usos.

## Exemplo

Título `Listar processos`, tipo PowerShell, conteúdo `Get-Process | Select-Object -First 5`.

## Usar em outro projeto

A lógica (`logic.py`: modelo, busca, preparo e revisão) e a execução (`runner.py`) não usam Qt. O
exemplo guarda, busca, prepara e revisa com uma IA de mentira. **Nada é executado.**

```python
import asyncio
import json

from featherbox_kit.ai import ChatResult
from featherbox_kit.data import MemoryData
from snippets import logic, runner


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {"risco": "baixo", "resumo": "Lista a pasta.", "motivos": []}
        return ChatResult(json.dumps(reply))


data = MemoryData()  # JsonData("meus.json") guarda em arquivo, sem cifrar
snippet = logic.make_snippet("Listar serviços", "dir /b\r\n", "cmd", "pasta, windows")
data.add(logic.COLLECTION, snippet.to_dict())

found = logic.search(logic.stored_snippets(data), "servicos")  # acentos não importam
assert [item.title for _, item in found] == ["Listar serviços"]

plan = runner.build_plan(found[0][1].kind, found[0][1].content)  # só prepara
assert plan.command == "dir /b"
print("Seria chamado assim:", plan.invocation)

outcome = asyncio.run(logic.review_command(MinhaIA(), None, plan.shell, plan.command))
assert outcome.review is not None and outcome.review.risk == "baixo"
print(logic.RISK_LABELS[outcome.review.risk], "-", outcome.review.summary)

try:
    logic.prepare_command("echo \u202eabc")  # caractere que inverte o texto na tela
except logic.SnippetError as error:
    print("Recusado:", error)
else:
    raise AssertionError("deveria recusar")
```

`review_command` nunca levanta erro de IA: sem revisão, `outcome.review` é `None` e
`outcome.failure` diz o motivo. Para executar, só no Windows, use `runner.CommandRun(plan, pasta)`,
em que `pasta` devolve um gerenciador de contexto com um `Path` temporário. **`CommandRun` não pede
aprovação:** mostre antes o comando exato, `plan.invocation` e `plan.cwd`, e só chame `start()` se a
pessoa confirmar, como fazem `ui.py` e `cli.py`.

Pela linha de comando:

```text
python -m snippets.cli buscar deploy --dados meus.json
python -m snippets.cli mostrar "Listar serviços" --dados meus.json
python -m snippets.cli revisar "Listar serviços" --dados meus.json --uso
python -m snippets.cli revisar --arquivo comando.txt --tipo powershell
python -m snippets.cli rodar "Listar serviços" --dados meus.json --pasta C:\projeto
```

- `revisar` e `rodar` enviam o tipo de terminal e o comando inteiro à DeepSeek, com a chave da
  variável de ambiente `DEEPSEEK_API_KEY`. No app a ferramenta usa o modelo Pro; aqui vale o padrão
  do cliente (Flash), que `--modelo deepseek-v4-pro` troca.
- `rodar` mostra a revisão, o comando exato, a forma de chamada e a pasta, e só executa se a pessoa
  digitar `rodar`. Com risco alto, sem chave, sem resposta válida ou com `--sem-revisao` (que não
  envia nada), é preciso digitar `assumo o risco`. O que foi digitado antes da pergunta é
  descartado.
- Não há opção que dispense a pergunta. Com a entrada ou a saída de erros redirecionada, `rodar`
  recusa com código 2; isso inclui alguns terminais do Git Bash (mintty), que não são um console do
  Windows. Use o Windows Terminal, o PowerShell ou o cmd.
- O código de saída de `rodar` é o do comando. O código 1 também indica que ele não foi executado, e
  130, que foi interrompido com Ctrl+C.

A tela, com os requisitos dela instalados, abre com `python -m snippets.ui`, e os snippets somem ao
fechar. Para guardá-los, use `python -m snippets.ui --dados meus.json`; é esse arquivo que a linha
de comando lê. **Ele não é cifrado:** não guarde senhas ou chaves nele, e desconfie de um arquivo
recebido de outra pessoa.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/snippets
```

Os testes executam de verdade apenas comandos inofensivos (`echo`, `exit`, `ping` em
`127.0.0.1`) e simulam a DeepSeek com o servidor local do `conftest.py`.
