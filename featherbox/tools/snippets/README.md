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
| PowerShell | `powershell.exe -NoLogo -NoProfile -NonInteractive -Command <comando>` |
| cmd, uma linha | `cmd.exe /d /s /c "<comando>"` |
| cmd, várias linhas | arquivo `.cmd` temporário (apagado ao terminar); em `for` use `%%i` |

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
