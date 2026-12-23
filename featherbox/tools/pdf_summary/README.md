# Resumidor de PDF ou link (`pdf_summary`)

Recebe um PDF ou o endereço de uma página pública e devolve um resumo estruturado (resumo,
pontos principais, prazos e datas, requisitos, pontos de atenção) feito pela DeepSeek.

- **IA:** DeepSeek Flash. O texto extraído só é enviado ao clicar em **Resumir** e sai do
  computador. O conteúdo é tratado como dado, não como instrução (isso reduz, mas não elimina,
  o risco de injeção de prompt).
- **Entrada:** arquivo `.pdf` ou link `http`/`https`; foco opcional. A linha de comando aceita também
  HTML e texto do computador.
- **Saída (`output_type`):** `texto`, `arquivo:md` (área temporária; use Salvar).
- **Limites:** 20 MB por arquivo ou download; 500 páginas; 200 mil caracteres de texto (o excesso
  é cortado, com aviso); 5 redirecionamentos; 60 s de download.
- **Não faz:** OCR de PDF digitalizado, PDF com senha, páginas que dependem de JavaScript ou login.
  Alguns sites recusam clientes automáticos (HTTP 403); nesse caso, salve a página em PDF.
- **Dependências:** `pypdf` (BSD-3-Clause), importado só ao ler um PDF, e `httpx` (BSD). Fora do
  Featherbox, PDF cifrado com AES que abre sem senha exige também o pacote `cryptography`.
- **Parâmetros pré-configuráveis:** `url`, `foco` (só preenchem a tela).

## Proteções no acesso a links (`featherbox_kit.net`)

- só `http` e `https`, sem usuário/senha no endereço;
- o nome é resolvido e **todos** os IPs precisam ser públicos (bloqueia loopback, redes privadas,
  link-local/metadados, CGNAT, multicast, reservados e formas IPv6 que embutem esses endereços);
- a conexão vai direto ao IP conferido, mantendo `Host` e SNI (sem janela para troca de DNS);
- cada redirecionamento é conferido de novo; cookies não são levados adiante;
- limite de tamanho também depois de descompactar;
- proxies do ambiente são ignorados (em redes que exigem proxy, baixe o arquivo e use o PDF).

Só a resposta 200 é aceita; 204 (sem conteúdo) e 206 (parte do arquivo) são recusadas.

## Usar em outro projeto

A lógica não usa Qt e recebe a IA por parâmetro: qualquer objeto com o método `chat` serve. O
exemplo usa respostas de mentira:

```python
import asyncio

from featherbox_kit.ai import AIError, ChatResult, Usage
from pdf_summary import logic


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. Em falha, levante AIError.
        reply = '{"titulo": "Edital", "resumo": "Seleção.", "prazos_e_datas": ["10/01"]}'
        return ChatResult(reply, usage=Usage(300, 40, 340))


async def main():
    documento = logic.extract_content("edital.txt", "Inscrições até 10/01.".encode())
    try:
        resumo = await logic.summarize(MinhaIA(), None, documento, "prazos")
    except (logic.SummaryError, AIError) as error:
        print("O resumo falhou:", error)
        return
    texto = logic.render(resumo, documento)
    print(texto)
    assert "## Prazos e datas" in texto and "- 10/01" in texto
    assert resumo.usage.total_tokens == 340


asyncio.run(main())
```

O segundo argumento de `summarize` é o nome do modelo; `None` usa o padrão do cliente.
`logic.read_file(caminho)` lê um PDF, HTML ou texto do computador. `logic.extract_content` recebe os
bytes. Os dois levantam `SummaryError`. `documento.truncated` indica que só o início foi lido.

Com um link e a DeepSeek, `logic.run` faz tudo e devolve o Markdown. O texto e o foco saem do
computador:

```text
import os
from featherbox_kit.deepseek import DeepSeekClient
from featherbox_kit.net import NetError  # endereço recusado ou download que falhou

client = DeepSeekClient(lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
texto = await logic.run(client, None, url="https://exemplo.com/artigo", focus="prazos")
```

Pela linha de comando, com a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m pdf_summary.cli edital.pdf --foco "prazos e requisitos" --saida resumo.md
python -m pdf_summary.cli --url https://exemplo.com/artigo --uso
python -m pdf_summary.cli edital.pdf --so-texto
```

`--so-texto` só extrai o texto, sem IA e sem chave. `-` lê da entrada padrão. O resultado sai na
saída padrão ou em `--saida`; avisos, tokens e erros, no stderr. `--modelo` troca o modelo. Um
arquivo existente só é trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m pdf_summary.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/pdf_summary
```

Usam DNS e HTTP simulados, uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real
é necessária.
