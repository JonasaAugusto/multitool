# Ping / Uptime (`ping`)

Envia um GET periódico para os endereços cadastrados (útil para manter acordado um serviço em
plano gratuito) e mostra situação, latência e disponibilidade desde que foi ligado.

- **Dependências:** `apscheduler` (MIT) e `httpx` (BSD), em `requirements.txt`; no Featherbox,
  extra `pip install .[ping]`.
- **Entrada:** endereços `http(s)` (no Featherbox, guardados cifrados no DuckDB; nunca no código).
- **Saída (`output_type`):** `texto` (situação exibida na tela; não gera arquivo).
- **Intervalo:** Configurações → Ping (padrão 10 min).
- **Privacidade:** começa desligado a cada execução; só há tráfego depois de "Ligar Ping" ou
  "Verificar agora". Ligado, há sinal na sidebar e no ícone da bandeja.
- **Serviço:** `service.PingService` continua rodando com a janela na bandeja; para ao sair. Se um
  backup restaurado não tiver endereços, o ping desliga.
- **Limites:** 60 segundos sem resposta contam como falha. Só o cabeçalho é lido, não o corpo.

## Usar em outro projeto

A verificação e o serviço não usam Qt. O exemplo acompanha dois endereços com o serviço e troca a
rede por respostas de mentira; para verificar de verdade, tire o `transport`.

```python
import asyncio
from types import SimpleNamespace

import httpx

from featherbox_kit.data import MemoryData
from featherbox_kit.events import Event
from ping.service import PingService


class Contexto:
    """O que o serviço precisa do seu projeto."""

    data = MemoryData()  # JsonData("ping.json") guarda em arquivo, sem cifrar
    settings = SimpleNamespace(ping_interval_minutes=5)
    data_restored = Event()  # emita se trocar os dados por fora do serviço

    def run_async(self, coroutine):
        return asyncio.create_task(coroutine)

    def confirm_change(self):
        """Os endereços mudaram."""

    def notify(self, title, message):
        print(title, message, sep="\n")  # chamado quando um endereço para de responder

    def set_signal(self, level, text):
        print(f"[{level}] {text}")

    def clear_signal(self):
        print("Ping desligado")


def resposta(request):
    return httpx.Response(200 if request.url.host == "ok.exemplo" else 503)


async def main():
    service = PingService(Contexto(), transport=httpx.MockTransport(resposta))
    service.add_target("ok.exemplo/saude")
    service.add_target("https://fora.exemplo")
    checked = asyncio.Event()
    service.changed.subscribe(lambda: checked.set() if service.history else None)
    service.set_active(True)  # verifica agora e a cada 5 minutos, enquanto o laço rodar
    await asyncio.wait_for(checked.wait(), 10)
    assert service.history["https://ok.exemplo/saude"].last.ok
    assert service.history["https://fora.exemplo"].last.status == 503
    service.shutdown()
    await asyncio.sleep(0)  # deixa o agendador parar


asyncio.run(main())
```

O serviço exige um laço asyncio em execução e deve ser usado só na thread dele. `shutdown()` para
tudo; `set_active(False)` só desliga.

Para verificar sem serviço, com o seu próprio laço, use a lógica:

```text
from ping import logic

async with logic.open_client() as client:
    async for rodada in logic.monitor(["https://exemplo.com"], client, times=3, interval=30):
        for url, resultado in rodada:
            print(url, resultado.ok, resultado.detail)
```

Pela linha de comando:

```text
python -m ping.cli https://exemplo.com/saude outro.exemplo.com
python -m ping.cli https://exemplo.com --vezes 12 --intervalo 300 --json --saida ping.jsonl
```

O código de saída é 0 se todos os endereços responderam bem em todas as verificações e 1 se algum
falhou. O intervalo é em segundos, no mínimo 5. `--json` escreve um objeto por linha. Um arquivo
existente só é trocado com `--substituir`.

A tela, com os requisitos dela instalados, abre com `python -m ping.ui`, e os endereços somem ao
fechar. Para guardá-los, use `python -m ping.ui --dados ping.json`. **Esse arquivo não é cifrado:**
não ponha nele endereços com senha ou token. Em janela própria, o ping para quando a tela fecha, e
o intervalo é de 10 minutos; ao montar a tela no seu programa, mude-o com
`StandaloneContext("ping", settings={"ping_interval_minutes": 5})`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/ping
```

Nenhum teste usa a rede.
