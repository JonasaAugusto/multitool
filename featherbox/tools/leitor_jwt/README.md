# Leitor de JWT (`leitor_jwt`)

Mostra o que está escrito em um JWT e, à parte, confere a assinatura com a chave que você informar.

- **Dependências:** `PyJWT` (MIT) e `cryptography` (Apache-2.0 ou BSD), em `requirements.txt`. Só a
  conferência da assinatura as usa; a leitura fica na biblioteca padrão.
- **Entrada:** um token de até 256 KB, com ou sem `Bearer`; para conferir, o algoritmo e a chave.
- **Saída (`output_type`):** `texto` (o resultado na tela; não gera arquivo).

## Ler não é conferir

O conteúdo de um JWT não é cifrado: qualquer pessoa pode lê-lo, e qualquer pessoa pode escrever outro.
Só a assinatura diz se ele saiu de quem tem a chave.

| Na tela | O que quer dizer |
|---|---|
| Decodificado. A assinatura não foi verificada. | é o que está escrito, e pode ter sido forjado |
| Assinatura válida para esta chave | o token não mudou desde que foi assinado com essa chave |
| Assinatura inválida | o token foi alterado ou assinado com outra chave |
| Não foi possível verificar | nada se sabe da assinatura; o motivo aparece junto |

Mudar o token, a chave, o algoritmo ou a opção de base64 apaga o resultado anterior.

O prazo fica em linha própria, porque é outra pergunta: um token expirado pode ter assinatura válida,
e um forjado pode estar "dentro do prazo". Ele é calculado pelo relógio do computador, sem tolerância,
na hora mostrada ao lado:

| Prazo | O que quer dizer |
|---|---|
| dentro do prazo | há `exp`, e ele ainda não chegou |
| expirado | o momento de `exp` já passou |
| ainda não vale | o momento de `nbf` ainda não chegou |
| sem prazo | o token não traz `exp` |
| prazo ilegível | `exp` ou `nbf` não é uma data que se possa ler |

## Algoritmos e chaves

| Algoritmos | Chave |
|---|---|
| HS256, HS384, HS512 | o segredo, como texto ou em base64 |
| RS256, RS384, RS512, PS256, PS384, PS512 | pública RSA |
| ES256, ES384, ES512 | pública P-256, P-384 ou P-521 |
| EdDSA | pública Ed25519 ou Ed448 |

A chave pública pode vir em PEM, certificado em PEM, JWK ou JWKS.

## O que é recusado

- **Escolher o algoritmo pelo token.** Quem forja um token também escreve o cabeçalho; use o que o
  emissor informou. Se os dois forem diferentes, nada é conferido.
- **`alg: none`**, em qualquer grafia: é um token sem assinatura.
- **Chave pública como segredo HMAC.** A chave pública é conhecida de todos: aceitá-la como segredo
  deixaria qualquer pessoa assinar.
- **Chave privada.** Ela não é necessária para conferir e não deve ser colada em lugar nenhum.
- **Chave indicada pelo token** (`jku`, `x5u`, `jwk`, `x5c`): aparece um aviso, e nada é buscado.
- **Cabeçalho com chave repetida, `crit` desconhecido ou `b64`:** programas diferentes leriam coisas
  diferentes.

Segredo curto e chave RSA pequena são aceitos, com aviso.

## Limites

- Token cifrado (JWE) não é aberto.
- A cadeia e a validade de um certificado não são conferidas: só a chave dele é usada.
- Revogação, emissor (`iss`), destinatário (`aud`) e permissões não são conferidos. Assinatura válida
  não quer dizer que o token deva ser aceito.

## Privacidade

- Nada sai do computador, e a ferramenta não grava o token, a chave nem o resultado. Um erro
  inesperado vai para o log só com o tipo dele.
- O segredo HMAC é digitado sem aparecer. "Limpar tudo" e o encerramento do programa esvaziam os
  campos. Trocar de tela não esvazia.
- O que você copia passa pela área de transferência do sistema, que pode guardar histórico. A
  ferramenta não mexe nela.
- Um token dentro do prazo dá acesso a quem o vê: cuidado com capturas de tela.

## Usar em outro projeto

A lógica não usa Qt. O exemplo monta um token HS256 só com a biblioteca padrão:

```python
import base64
import hashlib
import hmac
import json

from leitor_jwt.logic import Status, decode, verify

SEGREDO = "segredo-ficticio-com-mais-de-32-bytes"


def b64(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).decode().rstrip("=")


partes = [b64(json.dumps(p).encode()) for p in ({"alg": "HS256"}, {"sub": "fulana", "exp": 1})]
texto = ".".join(partes)
token = f"{texto}.{b64(hmac.digest(SEGREDO.encode(), texto.encode(), hashlib.sha256))}"

lido = decode(token)  # nada aqui foi conferido
assert lido.payload["sub"] == "fulana" and lido.time_state == "expirado"

assert verify(token, "HS256", SEGREDO).status is Status.VALID  # só a assinatura, não o prazo
assert verify(token, "HS256", "outro-segredo").status is Status.INVALID
```

`verify` também devolve `NOT_VERIFIED`, com o motivo em `message`. As duas funções levantam `JwtError`,
com mensagem pronta e sem trecho do token nem da chave. Só `Status.VALID` quer dizer que a assinatura
confere: trate todo o resto como não confiável.

Pela linha de comando, o token e a chave vêm de arquivos ou da entrada padrão (`-`), nunca como
argumento, que ficaria no histórico do terminal:

```text
python -m leitor_jwt.cli ler token.txt
python -m leitor_jwt.cli verificar token.txt --algoritmo RS256 --chave publica.pem
python -m leitor_jwt.cli verificar token.txt --algoritmo HS256 --pedir-segredo
```

Códigos de saída: 0 certo (em `verificar`, só se a assinatura for válida), 1 inválida, não verificada ou
falha, 2 uso errado.

A tela, com os requisitos dela instalados, abre com `python -m leitor_jwt.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/leitor_jwt
```

As chaves são geradas na hora e os tokens são fictícios.
