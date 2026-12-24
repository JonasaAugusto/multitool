# Snippets (`snippets`)

Biblioteca de comandos e trechos com busca, cópia e um terminal embutido (Windows PowerShell ou
cmd). Nada vem pré-cadastrado.

- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Entrada:** título, tipo (PowerShell, cmd ou só texto), etiquetas, descrição e conteúdo
  (no Featherbox, guardados cifrados via `ctx.data` e incluídos no backup).
- **Saída (`output_type`):** `texto` (cópia e saída do terminal; não gera arquivo).
- **Parâmetros pré-configuráveis:** `busca`.

## Como um comando é executado

1. Só pelos botões **Revisar e rodar** e **Rodar sem revisão**, e sempre passando pela aprovação
   do item 5. Abrir a tela, buscar, selecionar, receber parâmetros ou
   restaurar um backup nunca executa nada.
2. O comando é preparado (quebras de linha normalizadas, linhas vazias nas pontas removidas) e
   recusado se tiver caractere invisível ou que se disfarce (inversão de direção, largura zero,
   espaço especial) ou se passar de 8.000 caracteres.
3. **Revisar e rodar** mostra o texto exato que iria à DeepSeek (modelo pro), sem enviar. Só
   **Enviar agora** envia, e enviar não é aprovar: nada é executado aí. Veja abaixo o que é trocado.
   **Rodar sem revisão** não envia nada e pede a confirmação a mais. Sem chave, não há envio e o
   modal diz que não houve revisão.
4. O mesmo texto passa pela verificação local (veja abaixo), que não usa a internet. O risco final é
   o maior entre ela e a IA.
5. Um modal mostra os alertas locais, a avaliação da IA, o comando exato, a forma de chamada e a
   pasta (a do usuário). Enter, Esc e fechar a janela negam. É preciso marcar uma caixa quando não
   houve revisão (sem chave, com erro ou resposta fora do formato), quando o risco final é alto e
   quando a verificação local não conhece tudo o que há no comando.
   Editar o comando, mudar o tipo, abrir outro snippet ou trocar de tela fecha a prévia ou cancela
   a revisão, e nada roda.
6. A mesma string revisada é a executada, mesmo que o editor mude nesse intervalo:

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

## Gerar um comando a partir de uma descrição

Em **Descrever e gerar**, escreva o que quer e escolha o terminal. **Gerar comando** mostra o texto exato
que iria à DeepSeek; só **Enviar agora** envia.

- **Nada é executado nem salvo.** O comando vai para o editor como snippet novo. Para rodá-lo, o caminho é
  o mesmo de qualquer outro: revisão, prévia e aprovação. Não há opção que gere e rode.
- **O comando gerado pode estar errado.** O risco mostrado é o maior entre o da IA e o da verificação
  local, e nenhum dos dois garante que ele é seguro. Leia antes de usar.
- O que faltar na descrição fica como lacuna, por exemplo `<PREENCHER_PASTA>`. Enquanto houver uma no texto,
  os botões de rodar e o `rodar` da linha de comando só avisam, também depois de salvar e reabrir. Outros
  usos de `<` e `>` (redirecionamento, XML, HTML) não contam.
- Um `<NOME>` em maiúsculas que a IA escreveu sem declarar também vira lacuna, a não ser que pareça XML ou
  HTML. Num redirecionamento como `sort <ENTRADA> SAIDA.TXT` isso é engano: escreva o nome no lugar.
- Copiar pelo botão um comando de risco alto, com lacuna ou com parte não avaliada mostra o aviso e pergunta
  antes. Vale para qualquer comando da biblioteca, gerado ou seu, pela verificação local.
- Caminho, endereço ou e-mail que está no comando e não na descrição é apontado, porque a IA pode ter
  inventado. Outros valores inventados, como um nome de serviço, não são percebidos.
- Comando vazio, com caractere invisível, com mais de 8.000 caracteres ou de outro terminal é recusado.
- Se o editor tem algo não salvo, a tela pergunta antes de trocar. Se você negar, o comando fica à parte.
- O risco dado pela IA na geração vale enquanto a tela existir. Depois de reabrir o app, a pergunta ao copiar
  usa só a verificação local.

Senhas, chaves e tokens reconhecidos na descrição, inclusive em frases como "a senha é ...", são sempre
trocados por marcadores. O marcador fica no comando, como lacuna, e quem escreve o valor é você. Dados
pessoais também são trocados, salvo se você desmarcar a caixa, e voltam ao comando recebido. Uma senha em
palavra comum sem "é", ":" ou aspas (`usuário ana e senha abacate`) não é reconhecida: leia a prévia.

## O que é enviado à IA na revisão

- Vão o tipo de terminal, o comando e as instruções da revisão. Título, etiquetas, descrição e pasta
  não vão.
- Senhas, chaves e tokens **reconhecidos** são trocados por marcadores como `[[TOKEN-a1b2-1]]`. A tela
  e a linha de comando dizem antes do envio a linha e o tipo de cada um, sem mostrar o valor.
- O comando executado continua o original, com o segredo. Ele aparece por inteiro na caixa do comando
  exato e no terminal.
- **CPF, CNPJ, e-mail e telefone** também são trocados, salvo se você desmarcar a caixa ou usar
  `--sem-mascara`, e voltam no texto da revisão. Não são trocados: endereço com variável
  (`%USERNAME%@empresa.com`), pedaço de regex (`\w+@empresa\.com`) e `git@servidor`.
- Às vezes o dado oculto é justamente o que o comando faz: o destino de uma conexão (`scp dados.zip
  ana@servidor.com:/tmp`) ou um número sem pontuação, que pode ser tamanho, limite ou identificador. A
  ferramenta avisa antes do envio e você decide se manda como está.
- **Caminhos, nomes de pessoa e de computador e o resto do comando saem como estão**, porque ajudam a
  avaliar o risco. Leia a prévia antes de enviar.
- A IA não vê o que há dentro do trecho trocado. A verificação local vê, porque lê o comando original.

O detector junta duas listas: os formatos que o kit conhece (tokens do GitHub, `Bearer`, senha em URL,
`senha=...`) e as opções de senha de cada comando, em `masking.py`:

| Onde | Exemplos do que é trocado |
|---|---|
| Internet | `curl -u ana:SENHA` (o par inteiro), `--password`, cabeçalhos `Authorization`, `Cookie` e `X-Api-Key` |
| Bancos | `mysql -pSENHA`, `PGPASSWORD=`, `sqlcmd` e `bcp -P`, `redis-cli -a`, `sqlplus ana/SENHA` |
| Windows | `net use`, `net user`, `cmdkey /pass`, `schtasks /rp`, `runas`, `ConvertTo-SecureString "..."` |
| Outros | `sshpass -p`, `docker login -p`, `7z` e `rar -p`, `echo SENHA \| runas` |
| Variáveis | `$env:X_TOKEN=`, `set`, `setx`, `export` e `-e NOME=`, quando o nome indica senha |

Na dúvida em uma opção de senha, ele troca: em `mysql --password vendas`, `vendas` pode ser só o banco.
Variável no lugar da senha (`$senha`, `%SENHA%`) continua visível, porque não é o valor.

**O detector não garante que toda senha seja achada.** O que ainda escapa:

- senha em comando ou opção que não está nas listas, como a de um programa seu chamado com
  `programa.exe ana MinhaSenha`;
- senha em variável de nome neutro (`$x = "MinhaSenha"`), em comentário ou escrita por `echo` em um
  arquivo de respostas;
- senha montada em pedaços (`"Minha" + "Senha"`) ou em Base64 fora de um cabeçalho;
- token de um serviço desconhecido, sem um nome que o indique.

Na dúvida, use **Rodar sem revisão**, e prefira não deixar segredos em comandos.

## Verificação local

`rules.py` separa o texto em comandos e palavras como o terminal faria e procura, sem executar nada:

| Risco | O que procura |
|---|---|
| Alto | apagar pastas ou vários arquivos, esvaziar arquivo, mover em massa, substituir sem perguntar (`/y`, `-Force`), enviar arquivo para a internet, formatar, sobrescrever discos, descartar histórico do Git; baixar e executar; código em Base64 ou montado em partes; desligar proteções; criar contas, serviços e tarefas; mexer na inicialização, no registro e em permissões |
| Médio | apagar um arquivo, gravar por cima (`>`), copiar e mover, parar serviços e programas, instalar pacotes, baixar arquivo, mudar variáveis permanentes |
| Não avaliado | qualquer comando, script, método ou opção que não esteja nas listas |

Aspas e crases no meio do nome, `^` do cmd, apelidos (`ri`, `iex`), parâmetros abreviados (`-rec`),
comandos encadeados e um terminal que chama outro (`cmd /c`, `powershell -c`, `bash -c`, `wsl`) são
desfeitos antes de comparar.

**Esta verificação não garante que um comando é seguro.** Ela só conhece os sinais de perigo que
estão na lista. Se não aparecer nenhum alerta, isso quer dizer apenas que ela não achou nada. Leia o
comando e, se não souber o que ele faz, não rode. Dois exemplos do que ela não percebe:

- um comando que mostra na tela um arquivo com senhas (`type senhas.txt`);
- um programa falso instalado no computador com o nome de um conhecido, como um `git.exe` trocado.

Outros detalhes:

- As regras **só aumentam** o risco dado pela IA; nunca o diminuem.
- **Não é um antivírus**, e há como escapar das regras.
- Ela não lê arquivos: `script.ps1`, `npm run` e `python arquivo.py` ficam como não avaliados.
- O conteúdo de variáveis não é conhecido: `Remove-Item $pasta` pede a confirmação a mais como não
  avaliado, porque `$pasta` pode ser uma unidade inteira.
- Apagar um caminho sem extensão (`del C:\dados`) é risco alto: o texto não diz se é um arquivo ou uma
  pasta inteira. Só apagar **um** arquivo de nome claro (`del rascunho.txt`) fica no risco médio.
- Risco médio aparece no aviso, mas não pede a confirmação a mais. É o caso de gravar por cima de **um**
  arquivo (`echo x > a.txt`, `copy a.txt b.txt`), renomear uma pasta e instalar um pacote.
- Um comando perigoso escrito dentro de um texto ou comentário pode dar alarme falso.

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

A lógica (`logic.py`: modelo, busca, preparo e revisão), a geração (`generate.py`), as regras (`rules.py`), a máscara do envio
(`masking.py`) e a execução (`runner.py`) não usam Qt. O exemplo guarda, busca, prepara e revisa com uma IA de mentira. **Nada é executado.**

```python
import asyncio
import json

from featherbox_kit.ai import ChatResult
from featherbox_kit.data import MemoryData
from snippets import logic, rules, runner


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

assessment = logic.assess(plan.shell, plan.command, outcome)
assert not assessment.needs_confirmation

# A IA disse "baixo", mas a regra local prevalece. O comando é só texto; nada é executado.
deletion = "Remove-Item -Recurse -Force pasta"
print([alert.reason for alert in rules.check("powershell", deletion)])
assessment = logic.assess("powershell", deletion, outcome)
assert assessment.risk == "alto" and assessment.needs_confirmation

try:
    logic.prepare_command("echo \u202eabc")  # caractere que inverte o texto na tela
except logic.SnippetError as error:
    print("Recusado:", error)
else:
    raise AssertionError("deveria recusar")
```

Para gerar um comando, também sem executar:

```text
pedido = generate.prepare("listar os 5 maiores arquivos", "powershell")
pedido.sending().text                                  # o texto exato que será enviado
gerado = await generate.generate(ia, None, pedido)     # AIError se a resposta não servir
gerado.command, gerado.headline, gerado.placeholders
gerado.needs_warning                                   # avise antes de deixar copiar ou usar
```

Para mostrar antes o que será enviado na revisão, monte o pedido uma vez e envie esse mesmo:

```text
pedido = logic.review_request(plan.shell, plan.command)
pedido.sending().text      # o texto exato, com os segredos trocados
pedido.withheld            # ("linha 1: token do GitHub",)
await logic.send_review(ia, None, pedido)
```

`review_command` faz os dois passos de uma vez, também com os segredos trocados. Ela nunca levanta erro de IA: sem revisão, `outcome.review` é `None` e
`outcome.failure` diz o motivo. Para executar, só no Windows, use `runner.CommandRun(plan, pasta)`,
em que `pasta` devolve um gerenciador de contexto com um `Path` temporário. **`CommandRun` não pede
aprovação:** mostre antes o comando exato, `plan.invocation` e `plan.cwd`, e só chame `start()` se a
pessoa confirmar, como fazem `ui.py` e `cli.py`. Se `assess(...).needs_confirmation` for verdadeiro,
peça uma confirmação a mais.

Pela linha de comando:

```text
python -m snippets.cli buscar deploy --dados meus.json
python -m snippets.cli mostrar "Listar serviços" --dados meus.json
python -m snippets.cli revisar "Listar serviços" --dados meus.json --uso
python -m snippets.cli revisar --arquivo comando.txt --tipo powershell
python -m snippets.cli revisar --arquivo comando.txt --tipo powershell --ver-envio
python -m snippets.cli gerar "listar os 5 maiores arquivos de C:\dados" --tipo powershell
python -m snippets.cli rodar "Listar serviços" --dados meus.json --pasta C:\projeto
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta. `rodar` não aceita `--sim`: pergunta antes do envio e, de novo,
antes de executar.

- `gerar` escreve só o comando na saída padrão (ou em `--saida`) e os avisos, a explicação e as lacunas na
  saída de erros. Não executa nada. O código é 0 mesmo com risco alto: não ligue a saída a um terminal.
  `--sem-mascara` envia os dados pessoais como estão; os segredos continuam trocados.
- `--ver-envio`, em `gerar`, `revisar` e `rodar`, mostra o que iria à IA e sai com 0, sem enviar, executar ou
  exigir chave.
- `revisar` e `rodar` enviam à DeepSeek o tipo de terminal e o comando, com os segredos e
  dados pessoais reconhecidos trocados e apontados na saída de erros. `--sem-mascara` libera só os pessoais. A chave vem da variável de ambiente `DEEPSEEK_API_KEY`.
  No app a ferramenta usa o modelo Pro; aqui vale o padrão do cliente (Flash), que
  `--modelo deepseek-v4-pro` troca.
- `rodar` mostra a revisão, o comando exato, a forma de chamada e a pasta, e só executa se a pessoa
  digitar `rodar`. Com risco alto (da IA ou da verificação local), com partes não avaliadas, sem chave, sem resposta válida ou com `--sem-revisao` (que não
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
