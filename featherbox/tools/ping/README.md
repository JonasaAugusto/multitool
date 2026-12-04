# Ping / Uptime (`ping`)

Envia um GET periódico para os endereços cadastrados (útil para manter acordado um serviço em
plano gratuito) e mostra situação, latência e disponibilidade desde que foi ligado.

- **Dependências:** `apscheduler` (MIT), em `requirements.txt`; extra `pip install .[ping]`.
- **Entrada:** endereços `http(s)` (guardados cifrados no DuckDB; nunca no código).
- **Saída (`output_type`):** `texto` (situação exibida na tela; não gera arquivo).
- **Intervalo:** Configurações → Ping (padrão 10 min).
- **Privacidade:** começa desligado a cada execução; só há tráfego depois de "Ligar Ping" ou
  "Verificar agora". Ligado, há sinal na sidebar e no ícone da bandeja.
- **Serviço:** `service.PingService` continua rodando com a janela na bandeja; para ao sair.
