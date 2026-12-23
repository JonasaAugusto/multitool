# Painel de status (`painel_status`)

Reúne os seus projetos, cada um com um ou mais endereços, e mostra o que está no ar. Nada vem
pré-cadastrado.

- **Dependências:** `httpx` (BSD), em `requirements.txt`.
- **Entrada:** nome do projeto e um endereço por linha (`rótulo | endereço` opcional). No
  Featherbox, guardados cifrados e incluídos no backup.
- **Saída (`output_type`):** `texto` (situação na tela; não gera arquivo).

## Funcionamento

**Verificar tudo** (ou **Verificar** num projeto) faz um GET em cada endereço, no máximo 8 ao mesmo
tempo, seguindo redirecionamentos, sem baixar o corpo e com limite de 60 s. Resposta abaixo de 400
conta como no ar. O projeto fica **No ar**, **Parcial** ou **Fora do ar**. Os resultados valem
enquanto a tela estiver aberta.

Não há agendamento nem requisição ao abrir a tela; para manter um serviço acordado, use a
ferramenta Ping / Uptime. Os cadastros das duas são separados, porque uma ferramenta não acessa os
dados da outra.

Endereços locais são aceitos de propósito (serviços em desenvolvimento).

## Usar em outro projeto

A verificação não usa Qt. O exemplo troca a rede por respostas de mentira; para verificar de
verdade, tire o `transport`.

```python
import asyncio

import httpx

from painel_status import logic


def resposta(request):
    return httpx.Response(200 if request.url.host == "ok.exemplo" else 503)


loja = logic.make_project("Loja", "API | ok.exemplo/saude\nSite | https://fora.exemplo")
urls = [endpoint.url for endpoint in loja.endpoints]
found = asyncio.run(logic.check_all(urls, transport=httpx.MockTransport(resposta)))
for endpoint in loja.endpoints:
    print(endpoint.label, found[endpoint.url].detail)
assert found["https://ok.exemplo/saude"].ok
assert found["https://fora.exemplo"].status == 503
assert logic.summarize(list(found.values())) == ("warn", "● Parcial: 1 de 2 sem resposta")
```

Falha de rede não levanta exceção: vira um resultado com `ok` falso. `ProjectError` é para nome ou
endereço inválido. `to_dict` e `project_from_dict` convertem um projeto para guardar em JSON.

**Não há proteção contra endereços internos.** Se os endereços vierem de outras pessoas, use
`featherbox_kit.net`.

Pela linha de comando:

```text
python -m painel_status.cli https://exemplo.com "API | api.exemplo.com/saude"
python -m painel_status.cli --arquivo lista.txt --json --saida situacao.jsonl
```

A lista tem um endereço por linha, com rótulo opcional (`rótulo | endereço`); `-` lê da entrada
padrão. O código de saída é 0 se tudo está no ar e 1 se algo falhou. `--json` escreve um objeto por
linha. Um arquivo existente só é trocado com `--substituir`.

A tela, com os requisitos dela instalados, abre com `python -m painel_status.ui`, e os projetos
somem ao fechar. Para guardá-los, use `python -m painel_status.ui --dados painel.json`. **Esse
arquivo não é cifrado:** não ponha nele endereços com senha ou token.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/painel_status
```

Nenhum teste usa a rede.
