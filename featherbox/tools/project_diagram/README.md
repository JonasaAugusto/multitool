# Diagrama de projeto (`project_diagram`)

Gera um diagrama [Mermaid](https://mermaid.js.org/) para documentar um projeto, com prévia na tela.

## De uma pasta (offline)

- Lê **apenas nomes** de pastas e arquivos. O único conteúdo aberto é o dos `.gitignore`.
- Sempre ignora `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, `build`, `target`
  e similares; arquivos `.env*`, chaves e credenciais não aparecem. Atalhos e junções não são
  seguidos.
- Respeita `.gitignore` da pasta escolhida e das subpastas (subconjunto das regras: `!`, `/`, `*`,
  `?`, `[..]`, `**`). Não lê `.gitignore` de pastas acima nem `.git/info/exclude`.
- Opções: profundidade, limite de itens, orientação, incluir arquivos (até 8 por pasta, o resto é
  resumido) e padrões extras a ignorar.

## De uma descrição (DeepSeek, modelo Flash)

O texto digitado é enviado à DeepSeek **somente ao clicar** em "Gerar com DeepSeek". A resposta é
tratada como não confiável: pede-se um JSON de nós e ligações, que é validado e convertido em
Mermaid pelo próprio app. Requer a chave da DeepSeek nas Configurações.

## Entrada e saída

- **Saída (`output_type`):** `texto` (copiar Mermaid), `arquivo:md`, `arquivo:mmd`, `arquivo:svg`,
  `arquivo:png` (gerados sob pedido; use Salvar).
- **Parâmetros pré-configuráveis:** `modo` (`pasta`/`texto`), `descricao` (só preenche a caixa).
- A prévia e as imagens SVG/PNG usam uma disposição própria; o visual difere do renderizador
  oficial do Mermaid.
- **Dependências:** nenhuma na lógica; o cliente da DeepSeek, que vem no kit, usa `httpx` (BSD). A
  prévia e as imagens usam o Qt.

## Usar em outro projeto

`logic.py` e `scan.py` não usam Qt. O diagrama de uma pasta não precisa de IA; o de uma descrição
aceita qualquer objeto com o método `chat` do protocolo `featherbox_kit.ai.AIClient`. O exemplo usa
uma pasta temporária e uma IA local de mentira, e roda sem rede nem chave.

```python
import asyncio
import json
import tempfile
from pathlib import Path

from featherbox_kit.ai import AIError, ChatResult, Usage
from project_diagram import logic, scan


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. As mensagens já pedem a resposta neste formato.
        reply = {
            "direction": "LR",
            "nodes": [{"id": "api", "label": "API"}, {"id": "bd", "label": "Banco", "shape": "db"}],
            "edges": [{"from": "api", "to": "bd", "label": "SQL"}],
        }
        return ChatResult(json.dumps(reply), usage=Usage(200, 60, 260))


# De uma pasta: só os nomes são lidos.
with tempfile.TemporaryDirectory() as folder:
    (Path(folder) / "src").mkdir()
    (Path(folder) / "src" / "main.py").touch()
    (Path(folder) / ".env").touch()
    result = scan.scan(Path(folder), max_depth=2)
text = logic.to_mermaid(result.graph)
print(text)
assert "main.py" in text and ".env" not in text


# De uma descrição: o texto vai para a IA.
async def main():
    messages = logic.build_messages("Uma API que grava num banco.")
    try:
        answer = await logic.describe(MinhaIA(), None, messages)
    except (logic.DiagramError, AIError) as error:
        print("O diagrama falhou:", error)
        return
    print(logic.to_markdown(answer.graph))
    assert 'n0 -->|"SQL"| n1' in logic.to_mermaid(answer.graph)
    assert answer.usage.total_tokens == 260


asyncio.run(main())
```

O segundo argumento de `describe` é o nome do modelo; `None` usa o padrão do cliente. O quarto,
opcional, fixa a orientação (`"TD"` ou `"LR"`). Pasta inexistente, descrição vazia ou grande demais e
resposta fora do formato levantam `DiagramError`; JSON inválido e falha de conexão, de chave ou do
serviço levantam `AIError`.

`render.to_png(grafo)` e `render.to_svg(grafo)` precisam do Qt e de um `QGuiApplication` já criado.

Para usar a DeepSeek, troque `MinhaIA()` pelo cliente que acompanha o kit. A descrição sai do
computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
answer = await logic.describe(client, None, messages)
```

Pela linha de comando:

```text
python -m project_diagram.cli pasta meu-projeto --profundidade 2 --formato md --saida mapa.md
python -m project_diagram.cli descricao descricao.txt --direcao TD --uso
```

- `pasta` não usa IA nem rede. As opções são as da tela: `--direcao`, `--profundidade`, `--limite`,
  `--ignorar`, `--sem-arquivos` e `--sem-gitignore`.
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
