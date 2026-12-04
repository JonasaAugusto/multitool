# Snippets (`snippets`)

Biblioteca de comandos e trechos com busca, cópia e um terminal embutido (Windows PowerShell ou
cmd). Nada vem pré-cadastrado.

- **Dependências:** nenhuma além do núcleo.
- **Entrada:** título, tipo (PowerShell, cmd ou só texto), etiquetas, descrição e conteúdo
  (guardados cifrados via `ctx.data`, incluídos no backup).
- **Saída (`output_type`):** `texto` (cópia e saída do terminal; não gera arquivo).
- **Parâmetros pré-configuráveis:** `busca`.
- **Reuso fora do app:** `logic.py` (modelo, busca, revisão) e `runner.py` (execução) não usam Qt.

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

## Exemplo

Título `Listar processos`, tipo PowerShell, conteúdo `Get-Process | Select-Object -First 5`.

## Testes

Os testes executam de verdade apenas comandos inofensivos (`echo`, `exit`, `ping` em
`127.0.0.1`) e simulam a DeepSeek com o servidor local do `conftest.py`.
