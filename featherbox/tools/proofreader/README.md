# Corretor PT-BR (`proofreader`)

Corrige ortografia e gramática ajustando o registro ao objetivo informado (README, mensagem
formal, post ou texto livre) e lista o que mudou. A lista vem da comparação, feita no próprio
computador, entre o texto enviado e o devolvido; o que pode apagar ou alterar conteúdo só entra com
o seu aceite.

- **Dependências:** `httpx` (BSD), em `requirements.txt`, usada só pelo cliente da DeepSeek.
- **Entrada:** texto e objetivo (opcional; sem ele o registro atual é mantido).
- **Saída (`output_type`):** `texto` (texto corrigido editável e lista de mudanças, que você aceita ou
  rejeita uma a uma)
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`.
- **Parâmetros pré-configuráveis:** `texto`, `objetivo`. Preencher parâmetros nunca envia nada.
- **Privacidade:** “Corrigir” mostra o texto exato que sairia; só “Enviar agora” envia, uma vez. Nada
  é guardado. E-mail, CPF, telefone, senha e outros formatos conhecidos são trocados por marcadores
  antes do envio e voltam ao texto corrigido. Nomes, endereços e o que não tem formato conhecido
  **não** são reconhecidos: leia a prévia. A caixa de máscara libera os dados pessoais, nunca as
  senhas e chaves reconhecidas. O conteúdo colado é delimitado e tratado como dado, não como instrução (isso reduz, mas não elimina,
  o risco de injeção de prompt). A resposta é validada e exibida como texto puro.
- **Limites:** 12.000 caracteres e 5.000 linhas por envio.

## O que espera a sua decisão

A IA pode cortar um parágrafo ou trocar um valor sem dizer. Por isso a lista dela só fornece os
motivos, e estas mudanças ficam fora do texto, com aviso:

- palavra, linha, emoji ou sinal retirado (menos artigo, preposição ou pronome curto, e palavra
  repetida em seguida) e resposta cortada no meio;
- palavra trocada por outra bem diferente, palavra acrescentada e parágrafo novo;
- número, data, valor, código como “B12”, link, e-mail, nome de arquivo e trecho de código;
- mês, dia da semana, “ontem” e “amanhã”, “manhã” e “noite”, número por extenso, “metade” e “dobro”,
  “mais” e “menos”, “máximo” e “mínimo” e unidades (“km” por “m”), também abreviados. Só a correção de
  grafia da mesma palavra (“terca” por “terça”) entra sozinha;
- negação que sai ou entra (não, nunca, sem, nem…) e palavra trocada pela contrária, como “legal” por
  “ilegal” ou “aprovada” por “reprovada”;
- dado mascarado que a IA apagou. Marcador que ela inventou ou alterou é descartado, com aviso;
- palavra com inicial maiúscula trocada, que pode ser um nome;
- trecho que mudou de lugar e quebra de linha que surgiu ou sumiu;
- as demais trocas de uma linha reescrita, para não misturar as duas versões.

Texto que encolhe mais de 10% ou cresce mais de 30% também gera aviso.

Na tela, cada mudança diz “Por decidir”, “Aceita” ou “Recusada”. As de cima vêm com “Confira”, começam
por decidir e ficam fora do texto até você aceitar. Use o mouse, a barra de espaço ou os botões “Aceitar
esta” e “Recusar esta”. “Aceitar todas” não as inclui: para decidi-las em bloco há dois botões, que pedem
confirmação. “Concluído” aparece quando nada falta decidir, mesmo com recusas; onde você recusou, o texto
fica como era. Os avisos continuam à vista. Se você editar o texto à mão, ela pergunta
antes de refazê-lo. Mudança só de espaço no fim da linha já entra e aparece à parte, no botão “Ver”.

**Limites.** A comparação não julga o sentido. Contrários e palavras quase iguais (“casa” e “caso”, “avó” e
“avô”) vêm de listas fixas e de prefixos (des-, in-, im-, ir-…): outros escapam, entram no texto e aparecem
só na lista. Em 20 trocas perigosas escritas antes de testar, duas passaram (“maio” por “março” e “tóxico”
por “atóxico”) e ganharam regra depois; não há medida nova desde então. O mesmo vale para pontuação, artigos e preposições. Em Markdown, dois espaços no fim da
linha são quebra de linha, e a IA pode tirá-los.

No sentido contrário, correções certas podem esperar: 3 de 40 frases comuns, também escritas antes de
testar, como “Nois” por “Nós” no começo da frase, que parece nome. São frases curtas, não textos reais.
Leia a lista antes de usar o texto.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from proofreader.logic import compose, correct, prepare

ORIGINAL = "Nos vamos a reunião.\n\nA multa é de R$ 5.000,00.\n\nNão envie o contrato."


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        # Esta resposta é ruim de propósito: perdeu o parágrafo da multa e o "Não".
        reply = {
            "texto_corrigido": "Nós vamos à reunião.\n\nEnvie o contrato.",
            "alteracoes": [{"original": "Nos", "correcao": "Nós", "motivo": "acentuação"}],
            "observacoes": [],
        }
        return ChatResult(json.dumps(reply), usage=Usage(120, 40, 160))


async def main():
    request = prepare(ORIGINAL, "mensagem formal")
    try:
        result = await correct(MinhaIA(), None, request)
    except AIError as error:
        print("A correção falhou:", error)
        return
    print(result.text)
    for alert in result.alerts:
        print("Atenção:", alert.message)
    for change in result.changes:
        print(f"{change.before!r} -> {change.after!r}", change.reason, change.risk)

    # O texto traz só as mudanças sem risco; full_text é a resposta inteira.
    assert result.text.startswith("Nós vamos à reunião.")
    assert "A multa é de R$ 5.000,00." in result.text and "Não envie" in result.text
    # Com os índices que o usuário aceitar, monte outra versão. Nenhum devolve o original.
    assert compose(request.original, result.changes, []) == ORIGINAL


asyncio.run(main())
```

O segundo argumento de `correct` é o nome do modelo; `None` usa o padrão do cliente. Texto vazio ou
grande demais levanta `InputError`, antes de qualquer envio. `Change.risk` diz por que a mudança
espera decisão e fica vazio se ela já entrou em `result.text`.

`preview(request)` devolve o que será enviado, a partir das mesmas mensagens; mostre-o antes de chamar
`correct`. `prepare(..., personal=False)` libera os dados pessoais, mas não as senhas reconhecidas.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. O texto sai do
computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await correct(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m proofreader.cli texto.md --ver-envio
python -m proofreader.cli texto.md --objetivo "mensagem formal" --mudancas --uso
python -m proofreader.cli - --saida corrigido.md --sim < texto.md
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

`--ver-envio` mostra o que sairia, já mascarado, e termina sem enviar nem pedir chave; `--sem-mascara`
libera os dados pessoais. Nos outros casos, a saída padrão traz só o texto, com as mudanças sem risco; avisos, mudanças, tokens e erros vão para
o stderr. Os avisos aparecem sempre; a lista, com `--mudancas`. `--aceitar-tudo` usa a resposta da IA
inteira, mesmo com perda, e mantém os avisos. Um arquivo existente só é trocado com `--substituir`, e
o original nunca é o destino. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m proofreader.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/proofreader
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
