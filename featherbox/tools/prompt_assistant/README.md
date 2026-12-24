# Assistente de prompt (`prompt_assistant`)

Descreva com suas palavras o que você quer e receba um prompt estruturado para colar em outra IA,
com o que a IA diz ter mudado e perguntas sobre o que ainda falta. Depois, peça ajustes em ciclos:
cada resposta vira uma versão, e duas versões quaisquer podem ser comparadas lado a lado.

- **IA:** DeepSeek Flash. Cada criação e cada ajuste é um pedido separado e cobrado, feito só depois
  da prévia e do clique em **Enviar agora**. A descrição, o prompt, o ajuste e as respostas saem do
  computador, tratados como dados, não como instrução (isso reduz, mas não elimina, o risco de
  injeção de prompt).
- **Máscara:** e-mail, CPF, telefone e outros dados reconhecidos viram marcadores e voltam na
  resposta; dá para desligar. Senhas, chaves e tokens reconhecidos são sempre mascarados. Nomes e
  endereços não são reconhecidos.
- **Versões:** as 30 últimas, só na memória. Voltar a uma antiga e comparar não usam IA. O texto
  editado à mão vira versão antes de um ajuste ou de uma troca.
- **Entrada:** descrição (até 20.000 caracteres) ou prompt pronto (até 40.000), destino (`geral`, `chat`, `codigo`, `imagem`,
  `sistema`) e idioma do prompt (`pt`, `en`).
- **Saída (`output_type`):** `texto` (editável, com botão Copiar). Nada é gravado em disco.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD).
- **Parâmetros pré-configuráveis:** `pedido`, `destino`, `idioma` (só preenchem a tela).

## Exemplo

Entrada: `quero um roteiro de testes para um formulário de cadastro`

Saída: um prompt com objetivo, contexto, formato esperado e marcadores como
`[campos do formulário]` para completar antes de usar.

## O que é avisado depois de cada resposta

- o prompt encolheu mais de 40% sem que o ajuste pedisse um texto menor;
- um marcador (`[público-alvo]`) ou uma variável (`{{nome}}`, `{nome}`, `${NOME}`, `$NOME`,
  `%NOME%`) não está mais no texto;
- um dado mascarado não voltou, ou a IA estragou o marcador dele.

Uma resposta cortada é recusada e não vira versão. Os avisos não percebem um requisito escrito em
palavras comuns que tenha sumido: para isso, use a comparação. Ela mostra o que mudou, não qual
versão funciona melhor.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json

from featherbox_kit.ai import AIError, ChatResult, Usage
from prompt_assistant import logic, versions


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "prompt": "Crie um roteiro de testes para o formulário com [campos].",
            "melhorias": ["O objetivo ficou explícito"],
            "perguntas": ["Quais são os campos?"],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    request = logic.build_request("quero testes para um formulário", "codigo", "pt")
    try:
        result = await logic.improve(MinhaIA(), None, request)
    except (logic.PromptError, AIError) as error:
        print("A criação do prompt falhou:", error)
        return
    print(result.prompt)
    print(logic.render_notes(result))
    assert "[campos]" in result.prompt
    assert result.questions == ["Quais são os campos?"]
    print("Tokens:", result.usage.total_tokens)
    assert result.usage.total_tokens == 380

    # Um ajuste é outro pedido. sending() mostra antes o texto exato que sai, já mascarado.
    history = versions.History()
    old = history.add("Crie testes para [campos] e [prazo].", "", versions.EDITED)
    request = logic.build_refinement(old.prompt, "mais claro", [("Quais campos?", "nome")])
    print(request.sending().text)
    result = await logic.improve(MinhaIA(), None, request)
    new = history.add(result.prompt, "mais claro", versions.AI)
    print(versions.describe(old.prompt, versions.compare(old, new)))
    assert "[prazo]" in result.warnings[0]


asyncio.run(main())
```

Os destinos estão em `logic.TARGETS` e os idiomas, em `logic.LANGUAGES`.

O segundo argumento de `improve` é o nome do modelo; `None` usa o padrão do cliente. Entrada vazia
ou grande demais levanta `PromptError` já em `build_request`, antes de qualquer envio. Uma resposta
cortada ou fora do formato levanta `AIResponseError`, com os tokens gastos em `usage`; falha de
conexão, de chave ou do serviço levanta `AIError`, a classe que inclui todas essas.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A descrição sai
do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
result = await logic.improve(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m prompt_assistant.cli pedido.txt --destino codigo --idioma en --notas
python -m prompt_assistant.cli - --saida prompt.txt --uso --sim < pedido.txt
python -m prompt_assistant.cli prompt.md --ajustar "mais curto" --ver-envio
python -m prompt_assistant.cli prompt.md --ajustar "mais curto" --saida novo.md
python -m prompt_assistant.cli novo.md --comparar prompt.md
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

`--ver-envio` mostra o que sairia e termina sem enviar; `--comparar` não usa IA. `--sem-mascara`
libera os dados pessoais, nunca as senhas reconhecidas.

A saída padrão traz só o prompt; avisos, notas, tokens e erros vão para o stderr. `--modelo` troca o modelo.
Um arquivo existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m prompt_assistant.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/prompt_assistant
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
