# Diagrama de projeto (`project_diagram`)

Gera um diagrama [Mermaid](https://mermaid.js.org/) para documentar um projeto, com prévia na tela.

## De uma pasta (offline)

- Lê **apenas nomes** de pastas e arquivos. O único conteúdo aberto é o dos `.gitignore`.
- Sempre ignora `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, `build`, `target`
  e similares; arquivos `.env*`, chaves e credenciais não aparecem. Atalhos e junções não são
  seguidos.
- Respeita o `.gitignore` da pasta escolhida, das subpastas e das pastas acima, até a raiz do
  repositório (a que tem `.git`); fora de um repositório, nada acima é lido. Uma pasta que o
  repositório exclui é recusada. É um subconjunto das regras: `!`, `/`, `*`, `?`, `[..]`, `**`. Não lê
  `.git/info/exclude` nem o `.gitignore` global.
  O arquivo pode estar em UTF-8, UTF-16 ou ANSI. Se não der para ler o da pasta escolhida, a leitura
  para; o de uma subpasta, ela aparece sem o que há dentro, com aviso.
- Opções: profundidade, limite de itens, orientação, incluir arquivos (até 8 por pasta, o resto é
  resumido) e padrões extras a ignorar.

- A leitura corre fora da tela e pode ser cancelada; depois de 5 segundos, um aviso diz que ela está
  demorando. Um disco de rede que não responde é abandonado, e a tela volta na hora. Na linha de
  comando, Ctrl+C cancela. No código, passe `stop=` a `scan.scan` ou `arrange.read`.

## De uma pasta, com IA (DeepSeek, modelo Flash)

Desenha a arquitetura provável a partir dos **nomes** de pastas e arquivos.

- **Sai do computador:** a lista de nomes, relativos à pasta escolhida, e as instruções. **Não sai:**
  conteúdo de arquivo, nome da pasta escolhida nem o caminho dela.
- "Ler nomes" só lê e mostra a lista, na qual se desmarca o que não deve sair; desmarcar uma pasta
  tira o que há dentro. "Gerar com DeepSeek" mostra o texto exato, e só "Enviar agora" envia.
- As exclusões da leitura local valem aqui, e o `.gitignore` vale sempre. Outros nomes com cara de
  chave ou senha (`.npmrc`, `id_ecdsa`, `*.jks`, `.ssh/`...) também ficam fora e são contados.
- Vão até 500 nomes (com a pasta escolhida, 499 numa leitura), os níveis de cima primeiro, e até 40
  arquivos por pasta. O que não coube aparece como aviso. Quando a leitura para no limite, não se
  sabe quantos itens faltaram: o aviso diz só que há mais.
- E-mail, CPF, telefone e segredos reconhecidos num nome viram marcadores. **Nome de pessoa ou de
  cliente não é reconhecido:** confira a prévia.
- Cada nome da resposta é conferido na lista enviada. Componente sem nenhum nome verdadeiro recebe
  "(suposição)" no próprio rótulo; nome inventado e nome sem lugar no diagrama são listados.

A conferência prova que os nomes existem, não que a arquitetura é aquela: as ligações são sempre
dedução da IA.

## De uma descrição (DeepSeek, modelo Flash)

O texto digitado, com senhas e dados pessoais reconhecidos trocados por marcadores, é enviado à
DeepSeek **somente ao clicar** em "Enviar agora", depois da prévia.

## O que a IA perdeu

Nas duas formas com IA, a resposta é tratada como não confiável: pede-se um JSON de nós e ligações,
que é validado e convertido em Mermaid pela ferramenta. Nada some calado: componente além do limite
de 80, id repetido, ligação solta e rótulo encurtado são contados junto do diagrama e no Markdown
exportado. Os outros formatos não levam os avisos. Resposta interrompida é recusada, e nenhum pedido
é refeito sozinho. As duas formas precisam da chave da DeepSeek.

## Entrada e saída

- **Saída (`output_type`):** `texto` (copiar Mermaid), `arquivo:md`, `arquivo:mmd`, `arquivo:svg`,
  `arquivo:png` (gerados sob pedido; use Salvar).
- **Parâmetros pré-configuráveis:** `modo` (`pasta`/`pasta-ia`/`texto`; só troca de aba), `descricao` (só preenche a caixa).
- A prévia e as imagens SVG/PNG usam uma disposição própria; o visual difere do renderizador
  oficial do Mermaid.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD). A
  prévia e as imagens usam o Qt.

## Usar em outro projeto

`logic.py`, `scan.py` e `arrange.py` não usam Qt. `scan` não precisa de IA; os outros dois
aceitam qualquer objeto com o método `chat` do protocolo `featherbox_kit.ai.AIClient`. O exemplo usa
uma pasta temporária e uma IA local de mentira, e roda sem rede nem chave.

```python
import asyncio
import json
import tempfile
from pathlib import Path

from featherbox_kit.ai import AIError, ChatResult, Usage
from project_diagram import arrange, logic, scan


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "direction": "LR",
            "nodes": [
                {"id": "api", "label": "API", "nomes": ["src/", "inventado/"]},
                {"id": "bd", "label": "Banco", "shape": "db"},
            ],
            "edges": [{"from": "api", "to": "bd", "label": "SQL"}],
        }
        return ChatResult(json.dumps(reply), usage=Usage(200, 60, 260))


# De uma pasta: só os nomes são lidos.
with tempfile.TemporaryDirectory() as folder:
    (Path(folder) / "src").mkdir()
    (Path(folder) / "src" / "main.py").touch()
    (Path(folder) / ".env").touch()
    result = scan.scan(Path(folder), max_depth=2)
    listing = arrange.listing(arrange.read(Path(folder)))
text = logic.to_mermaid(result.graph)
print(text)
assert "main.py" in text and ".env" not in text


# De uma descrição: o texto vai para a IA.
async def main():
    request = logic.prepare("Uma API que grava num banco.")
    try:
        answer = await logic.describe(MinhaIA(), None, request)
    except (logic.DiagramError, AIError) as error:
        print("O diagrama falhou:", error)
        return
    print(logic.to_markdown(answer.graph, notes=logic.notes_text(answer.warnings)))
    assert 'n0 -->|"SQL"| n1' in logic.to_mermaid(answer.graph)
    assert answer.usage.total_tokens == 260

    # Dos nomes de uma pasta: mostre request.sending().text antes de enviar.
    request = arrange.prepare(listing)
    assert "main.py" in request.sending().text and ".env" not in request.sending().text
    arranged = await arrange.arrange(MinhaIA(), None, request)
    print(arrange.report(arranged))
    assert arranged.groups["n0"] == ("src/",) and arranged.invented == ("inventado/",)
    assert arranged.graph.nodes[1].label == "Banco (suposição)"


asyncio.run(main())
```

O segundo argumento de `describe` é o nome do modelo; `None` usa o padrão do cliente. O quarto,
opcional, fixa a orientação (`"TD"` ou `"LR"`); `arrange` recebe os mesmos quatro. Pasta inexistente,
descrição vazia ou grande demais e nome a tirar que não está na lista levantam `DiagramError`;
resposta fora do formato, JSON inválido, resposta interrompida e falha de conexão, de chave ou do
serviço levantam `AIError`.

`render.to_png(grafo)` e `render.to_svg(grafo)` precisam do Qt e de um `QGuiApplication` já criado.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A descrição sai do
computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
answer = await logic.describe(client, None, request)
```

Pela linha de comando:

```text
python -m project_diagram.cli pasta meu-projeto --profundidade 2 --formato md --saida mapa.md
python -m project_diagram.cli pasta-ia meu-projeto --sem clientes/ --ver-envio
python -m project_diagram.cli pasta-ia meu-projeto --sem clientes/ --formato md --saida mapa.md
python -m project_diagram.cli descricao descricao.txt --direcao TD --uso --sim
```

- `pasta` não usa IA nem rede. As opções são as da tela: `--direcao`, `--profundidade`, `--limite`,
  `--ignorar`, `--sem-arquivos` e `--sem-gitignore`.
- `pasta-ia` envia os nomes à DeepSeek. `--sem` tira um nome, ou uma pasta com o que há dentro, e pode
  se repetir; um nome que não está na lista é erro, e nada sai. A conferência vai para o stderr.
- `--ver-envio`, em `pasta-ia` e `descricao`, mostra o texto exato e sai sem enviar nem pedir chave.
  Sem ele, o comando mostra o mesmo texto e pergunta antes de enviar. Em scripts, use `--sim`, que
  envia sem perguntar; sem terminal e sem `--sim`, nada sai. `--sem-mascara` libera os dados pessoais, nunca os segredos.
- `descricao` envia o texto do arquivo à DeepSeek, com a chave na variável de ambiente
  `DEEPSEEK_API_KEY`; o nome do arquivo não é enviado. `--modelo` troca o modelo e
  `DEEPSEEK_BASE_URL` muda o endereço da API.
- `--formato` aceita `mmd` (padrão) e `md`. PNG e SVG são desenhados pela tela.
- Um arquivo existente só é trocado com `--substituir`. Contagem, avisos e erros vão para o stderr.

A tela, com os requisitos dela instalados, abre com `python -m project_diagram.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/project_diagram
```

Usam uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real é necessária.
