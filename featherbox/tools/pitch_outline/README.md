# Estrutura de pitch (`pitch_outline`)

Parte de notas ou de um README e sugere título, gancho, slides com tópicos e dicas, ajustados ao
público e à duração. O resultado é Markdown editável, que vira um PPTX no próprio computador.

- **Dependências:** `python-pptx` (MIT), só na exportação; o cliente da DeepSeek, que vem no kit, usa
  `httpx` (BSD).
- **Entrada:** texto colado ou arquivo `.md`/`.txt` (UTF-8 ou Windows-1252, até 200 KB), público e
  duração. De um `.md` saem imagens, selos, HTML e blocos de código com mais de 15 linhas; a tela diz
  o que saiu e devolve o original com um clique.
- **Saída (`output_type`):** `texto` (Markdown editável e copiável) e `arquivo:pptx`
- **IA:** DeepSeek, modelo Flash (`ai_model` no `tool.toml`). Requer chave em Configurações ou
  `DEEPSEEK_API_KEY` no `.env`. Um pedido por geração, só por clique; exportar não usa a IA.
- **Parâmetros pré-configuráveis:** `descricao`, `publico`, `minutos`. Preencher parâmetros nunca envia nada.
- **Privacidade:** a prévia mostra o texto exato antes do envio. E-mail, telefone, CPF e outros dados
  reconhecidos viram marcadores e voltam ao resultado; senhas e chaves reconhecidas nunca saem nem
  voltam: aparecem como `[dado secreto omitido]`. Nomes e endereços não são reconhecidos.
- **Limites:** 40.000 caracteres de notas, 1 a 90 minutos, 30 slides (o que passar disso é avisado).

## O que é apontado para conferir

- Número, também por extenso, que não está nas notas com a mesma unidade ("30" não vale por "30%").
- Nome próprio, sigla ou código que não está nas notas.
- Tópico para o qual a IA não indicou um trecho que exista mesmo nas notas.
- Lacunas como `[informar número de usuários]`.

Não é percebida uma frase errada feita só com números e nomes das notas, um nome de uma palavra só no
começo da frase, nem um trecho verdadeiro que não sustenta o tópico. As notas são tratadas como dado,
não como ordem; isso reduz, mas não elimina, o risco de injeção de prompt.

## O PPTX

Capa e um slide por item em 16:9, com o objetivo nas anotações do orador e as dicas nas do último
slide. O que não cabe continua em outro slide, "(continuação)". O texto entra só como texto: sem link,
imagem, macro, fórmula nem endereço da internet. Autor e comentários ficam vazios. As cores são as do
tema, então um fundo escuro escolhido no PowerPoint troca também a cor do texto.

No Markdown, `<`, link e imagem que vieram da IA ou das notas saem com `\` na frente, para não virarem
HTML num visualizador; a leitura de volta desfaz isso. Linha que não é reconhecida vira tópico.

## Usar em outro projeto

A lógica não usa Qt e aceita qualquer IA: basta um objeto com o método `chat` do protocolo
`featherbox_kit.ai.AIClient`. O exemplo usa uma IA local de mentira e roda sem rede nem chave.

```python
import asyncio
import json
from datetime import UTC, datetime

from featherbox_kit.ai import AIError, ChatResult, Usage
from pitch_outline import checking, logic, slides


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "titulo": "Caixa de ferramentas",
            "gancho": "Dez aplicativos em um só.",
            "slides": [
                {
                    "titulo": "Problema",
                    "objetivo": "Mostrar a dor",
                    "topicos": [
                        {
                            "texto": "10 mil pessoas trocam de aplicativo o dia todo",
                            "trecho": "Aplicativo com várias ferramentas",
                        }
                    ],
                }
            ],
            "dicas": ["Mostre uma demonstração"],
        }
        return ChatResult(json.dumps(reply), usage=Usage(300, 80, 380))


async def main():
    request = logic.prepare("Aplicativo com várias ferramentas", audience="Clientes", minutes=5)
    try:
        outline = await logic.generate(MinhaIA(), None, request)
    except AIError as error:
        print("O roteiro falhou:", error)
        return
    print(logic.to_markdown(outline))
    print("Tokens:", outline.usage.total_tokens)
    assert outline.slides[0].title == "Problema"

    review = checking.review(
        outline, request.source, minutes=request.minutes, unsourced=outline.unsourced
    )
    print("\n".join(review.lines()))
    assert review.numbers == ("Dez aplicativos", "10 mil pessoas")

    edited = logic.to_markdown(outline).replace("10 mil", "Muitas")
    data = slides.to_pptx(logic.from_markdown(edited), now=datetime.now(UTC))
    assert data.startswith(b"PK")  # grave em um .pptx


asyncio.run(main())
```

`request.sending()` descreve o que sairia, a partir das mesmas mensagens que `generate` envia;
`notes.open_notes(nome, dados)` lê e limpa um arquivo. `outline.warnings` traz o que da resposta não foi
aproveitado. Resposta cortada levanta `IncompleteError`.

O segundo argumento de `generate` é o nome do modelo; `None` usa o padrão do cliente. Texto vazio
ou grande demais e duração fora do limite levantam `InputError`, antes de qualquer envio.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. As notas saem
do computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
outline = await logic.generate(client, None, request)
```

Pela linha de comando, com a DeepSeek e a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m pitch_outline.cli projeto.md --publico "investidores" --minutos 5 --uso
python -m pitch_outline.cli - --saida roteiro.md --sim < projeto.md
python -m pitch_outline.cli README.md --ver-envio
python -m pitch_outline.cli README.md --saida pitch.pptx
python -m pitch_outline.cli --de-markdown roteiro.md --saida pitch.pptx
```

Antes de enviar, o comando mostra no terminal as instruções e o texto exatos, já mascarados, e só envia se
você responder `s`. Sem ninguém no terminal, como num script ou com a entrada redirecionada, nada sai sem
`--sim`, que dispensa a prévia e a pergunta.

`--ver-envio` mostra o texto exato e sai sem enviar nem exigir chave. `--de-markdown` não usa a IA e, sem
as notas, não confere números nem nomes. `--sem-limpeza` mantém o arquivo como está e `--sem-mascara`
libera os dados pessoais, nunca as senhas reconhecidas. A saída padrão traz só o Markdown; avisos, o que
conferir, tokens e erros vão para o stderr. Um arquivo existente só
é trocado com `--substituir`. `--modelo` troca o modelo e
`DEEPSEEK_BASE_URL`, o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m pitch_outline.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/pitch_outline
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
