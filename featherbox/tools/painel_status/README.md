# Painel de status (`painel_status`)

Reúne os seus projetos, cada um com um ou mais endereços, e mostra o que está no ar. Nada vem
pré-cadastrado.

- **Dependências:** nenhuma além do núcleo.
- **Entrada:** nome do projeto e um endereço por linha (`rótulo | endereço` opcional). Guardados
  cifrados via `ctx.data` e incluídos no backup.
- **Saída (`output_type`):** `texto` (situação na tela; não gera arquivo).
- **Reuso fora do app:** `await logic.check_all(["https://exemplo.com"])` não usa Qt.

## Funcionamento

**Verificar tudo** (ou **Verificar** num projeto) faz um GET em cada endereço, no máximo 8 ao mesmo
tempo, seguindo redirecionamentos, sem baixar o corpo e com limite de 60 s. Resposta abaixo de 400
conta como no ar. O projeto fica **No ar**, **Parcial** ou **Fora do ar**. Os resultados valem
enquanto o app estiver aberto.

Não há agendamento nem requisição ao abrir a tela; para manter um serviço acordado, use a
ferramenta Ping / Uptime. Os cadastros das duas são separados, porque uma ferramenta não acessa os
dados da outra.

Endereços locais são aceitos de propósito (serviços em desenvolvimento).
