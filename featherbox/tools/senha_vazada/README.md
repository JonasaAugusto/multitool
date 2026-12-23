# Senha vazada (`senha_vazada`)

Diz se uma senha apareceu em vazamentos conhecidos, consultando a base Pwned Passwords, do
[Have I Been Pwned](https://haveibeenpwned.com/Passwords), sem enviar a senha.

- **Dependências:** `httpx` (BSD), em `requirements.txt`; no Featherbox, extra
  `pip install .[senha_vazada]`.
- **Entrada:** uma senha, digitada na tela ou no terminal.
- **Saída (`output_type`):** `texto` (o resultado na tela; não gera arquivo).

## Privacidade

- **O que sai do computador:** só os 5 primeiros caracteres do hash SHA-1 da senha, por HTTPS, para
  `api.pwnedpasswords.com`, e só depois do clique. O serviço devolve todos os finais de hash que
  começam assim, e a comparação é feita aqui. Como em qualquer acesso, ele também vê o seu IP.
- A senha e o hash completo nunca são enviados, guardados nem registrados em log. O pedido também
  fica fora dos registros do `httpx`, porque o endereço traz os 5 caracteres.
- O pedido usa `Add-Padding`: o serviço acrescenta linhas falsas, e o tamanho da resposta não
  denuncia o que foi consultado.
- Na tela, o campo esvazia antes da consulta. A busca inteligente nunca recebe a senha.
- Se a senha foi colada, ela continua na área de transferência: a ferramenta não mexe nela.

## Resultados

| Resultado | O que quer dizer |
|---|---|
| Vazada | está na base, com o número de vezes em que apareceu; não a use |
| Não encontrada | não está nesta base; isso não garante que seja boa |
| Não verificada | sem rede, serviço fora do ar, demora ou resposta estranha; nada se sabe da senha |

## Limites

- Uma senha fraca ou vazada há pouco pode não estar na base.
- A senha é consultada exatamente como foi digitada: espaços, acentos e maiúsculas contam.
- A consulta inteira tem 10 segundos.

## Usar em outro projeto

A consulta não usa Qt. O exemplo troca a rede por uma resposta de mentira; para consultar de
verdade, tire o `transport`.

```python
import asyncio

import httpx

from senha_vazada.logic import State, check


def resposta(request):
    assert request.url.path == "/range/5BAA6"  # é tudo o que sai sobre a senha "password"
    return httpx.Response(200, text="1E4C9B93F3F0682250B6CF8331B7EE68FD8:3")


def fora_do_ar(request):
    return httpx.Response(503)


vazada = asyncio.run(check("password", transport=httpx.MockTransport(resposta)))
assert vazada.state is State.FOUND and vazada.count == 3

falha = asyncio.run(check("password", transport=httpx.MockTransport(fora_do_ar)))
assert falha.state is State.UNVERIFIED  # nunca trate como "não encontrada"
print(falha.reason)
```

`check` só levanta `InputError`, para senha vazia ou com caractere inválido. Falha de rede vem no
resultado, com o motivo em `reason`.

Pela linha de comando, a senha é pedida sem aparecer:

```text
python -m senha_vazada.cli
```

Em scripts, `--entrada-padrao` lê a primeira linha da entrada padrão, em UTF-8. O PowerShell 5 troca
acentos por `?` ao passar texto a outro programa, e a senha consultada seria outra: nele, digite a
senha quando for pedida. A senha não é aceita como argumento nem por variável de ambiente, que ficam
no histórico ou podem ser lidos por outros programas.

Códigos de saída: 0 não encontrada, 1 não verificada ou falha, 2 uso errado, 3 vazada.

A tela, com os requisitos dela instalados, abre com `python -m senha_vazada.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/senha_vazada
```

Nenhum teste usa a internet: a requisição inteira é conferida em um servidor local.
