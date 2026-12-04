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
- **Dependências:** nenhuma além do núcleo.
- **Reuso fora do app:**

```python
from featherbox.tools.project_diagram import logic, scan

print(logic.to_mermaid(scan.scan(Path("meu-projeto"), max_depth=2).graph))
```
