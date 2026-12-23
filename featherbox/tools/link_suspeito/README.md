# Link suspeito (`link_suspeito`)

Procura indícios de golpe em um link ou em um e-mail salvo em `.eml`, explica cada um e dá um grau.

> **"Nenhum indício encontrado" NÃO significa que é seguro.** Em uma amostra de 35 golpes escrita antes
> de rodar a análise, só 16 foram apontados como suspeitos na primeira medição, e 20 depois de duas
> correções. Os outros passaram. Na dúvida, confirme por um canal que você mesmo procure.

- **Entrada:** um link colado, ou um arquivo `.eml` de até 25 MB.
- **Saída (`output_type`):** `texto` (o resultado na tela; não gera arquivo).
- **Dependências:** `tldextract` (BSD) e `confusable-homoglyphs` (MIT), em `requirements.txt`; a segunda
  opinião da IA usa `httpx`. No Featherbox, extra `pip install .[link_suspeito]`.

## Privacidade

- **A análise local não usa a internet.** O link não é aberto, porque abrir já avisa o golpista de que o
  seu endereço existe e pode baixar algo. Do e-mail, o HTML não é desenhado, imagens não são baixadas,
  programas não rodam e anexos não são abertos nem gravados.
- **Nada na tela é clicável.** `http` aparece como `hxxp`, para nenhum programa transformar em link.
- **Nada é guardado** nem registrado em log.

### O que a IA recebe, e só se você mandar

1. "Preparar texto para a IA" mostra o texto exato, que você pode mudar. Ainda não envia.
2. "Enviar este texto à DeepSeek" envia o que está na caixa, e só isso.

Antes de mostrar, a ferramenta troca o valor dos parâmetros dos links (`?id=…`), códigos longos no
caminho, a parte dos e-mails antes do `@` (`***`) e números de 6 dígitos ou mais, como CPF, telefone e
cartão (`#`). Do corpo vão até 4.000 caracteres; dos anexos, só nome e tipo.

Se o texto final parecer ter senha, token ou chave, o envio é recusado, e não há como forçar. **A limpeza
não reconhece tudo:** nomes, endereços de casa e uma senha escrita no meio de uma frase passam. Confira.

O texto pode trazer ordens para enganar a IA. Por isso ele vai isolado, a resposta é conferida, e a IA
**só pode subir o grau**: nunca baixa o da análise local. Frase dela dizendo que o item é confiável é
descartada, e links e telefones que ela citar são mascarados. Se ela falhar, a análise local continua.

## Graus

| Grau | Quando |
|---|---|
| Nenhum indício encontrado | nada reconhecido; não é garantia |
| Alguns indícios | um ou dois leves |
| Suspeito | um ou dois médios, ou três leves |
| Muito suspeito | um grave, ou três médios |

O mesmo indício repetido conta uma vez só.

## O que é procurado

- **No link:** nome parecido com o de uma marca, letras de outro alfabeto, endereço de outro site usado
  como disfarce, `usuario@` antes do nome verdadeiro, número de IP, endereço da sua rede, encurtador,
  porta incomum, falta de criptografia e arquivo de programa.
- **No e-mail:** remetente que usa o nome de uma marca, resposta que vai para outro endereço, falha de
  autenticação anotada pelo seu provedor, link que mostra um site e leva a outro, formulário ou programa
  no corpo, anexo perigoso e pressão no texto.

## O que não é detectado

Medido com amostras pequenas, feitas por quem escreveu as regras; não estimam a taxa real.

| Amostra | Golpes apontados | Alarmes falsos |
|---|---|---|
| Links, 2ª, na primeira rodada (a mais honesta) | 16 de 35 | 2 de 80 |
| Links, 2ª, depois de duas correções | 20 de 35 | 2 de 80 |
| Links, 1ª, escrita com as regras em mente | 32 de 32 | 0 de 68 |
| E-mails inventados | 8 de 10 | 3 de 10 |

"Apontado" é o grau "Suspeito" ou "Muito suspeito". Na segunda amostra, 12 dos 35 golpes terminam com
"Nenhum indício encontrado".

- **Passam:** site sem marca conhecida, encurtador, formulário público, arquivo em nuvem, golpe só de
  conversa e golpe só em imagem ou QR code.
- **Alarmes falsos:** programas baixados do site oficial, listas de discussão e empresas que enviam por
  plataformas de outras.
- A lista de marcas é curta. Os domínios dela foram conferidos em 2026-12-23.
- A lista de sufixos de domínio (Public Suffix List) vem no `tldextract` e é de 2025-04-07; terminações
  mais novas saem como desconhecidas.
- De uma mensagem encaminhada como anexo, são lidos os links e os anexos, mas não o remetente.
- A qualidade das respostas da IA não foi medida.

## Usar em outro projeto

A análise local não usa Qt, rede nem chave:

```python
from link_suspeito import logic

resultado = logic.analyze_link("http://banco.com.br.exemplo.xyz/entrar")
assert resultado.verdict == logic.STRONG
assert resultado.domain == "exemplo.xyz"  # quem controla o link
for indicio in resultado.findings:
    print(indicio.level, indicio.title, "-", indicio.evidence)

nada = logic.analyze_link("https://exemplo.com.br/")
assert nada.verdict == logic.NOTHING  # nunca trate como "seguro"
assert "NÃO significa que é seguro" in logic.advice(nada.verdict)
```

Para um e-mail, `logic.analyze_email(dados)`, com os bytes do `.eml`. `InputError` traz a mensagem pronta
para o usuário. Os textos do resultado vêm de fora: mostre-os como texto puro, nunca como HTML.

A segunda opinião aceita qualquer objeto com o método `chat` de `featherbox_kit.ai.AIClient`:

```text
from link_suspeito import ai_review

texto = ai_review.prepare(resultado)                   # mostre e deixe a pessoa mudar
opiniao = await ai_review.review(cliente, None, texto)  # SecretFound se houver senha
grau = ai_review.combined(resultado.verdict, opiniao)   # nunca menor que o local
```

Pela linha de comando:

```text
python -m link_suspeito.cli "https://exemplo.com/entrar"
python -m link_suspeito.cli --eml mensagem.eml --json
python -m link_suspeito.cli "https://exemplo.com/entrar" --ia
```

Com `--ia`, o texto aparece antes e só sai se você digitar "enviar"; em scripts, use `--confirmo-envio`. A
chave é lida de `DEEPSEEK_API_KEY`. O código de saída é 0 quando a análise termina, seja qual for o grau;
1 é falha, inclusive da IA, e 2 é uso errado.

A tela, com os requisitos dela instalados, abre com `python -m link_suspeito.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/link_suspeito
```

Nenhum teste usa a internet nem a IA real.
