# Resumidor de PDF ou link (`pdf_summary`)

Lê um PDF inteiro ou uma página pública, resume por partes e responde a perguntas, sempre dizendo de
que página saiu cada ponto. A leitura e o OCR são feitos no computador; o resumo e as respostas, pela
DeepSeek.

## Como funciona

1. **Ler.** O arquivo é lido ao ser escolhido, sem sair do computador. Um link só é acessado no clique.
   Dá para ver e salvar o texto sem IA e sem chave.
2. **OCR, se quiser.** As páginas digitalizadas são contadas e reconhecidas neste computador, só no
   clique. Cancelar guarda as que ficaram prontas. As que não passarem pelo OCR ficam fora do resumo, e
   isso aparece antes e depois do envio.
3. **Ver o que vai sair.** "Resumir" e "Perguntar" mostram o texto exato, o que foi mascarado, quantos
   pedidos são e o custo máximo estimado. Nada foi enviado até aqui.
4. **Enviar agora.** Um documento grande vai em partes de até 60 mil caracteres, um pedido por parte.
   Cancelar guarda o que chegou; "Resumir" de novo, ou o botão da parte que faltou, só pede o que falta.
5. **Juntar** as partes num resumo só é outro pedido, com a própria prévia. Cada pergunta também.

E-mail, CPF, telefone e outros dados pessoais são trocados por marcadores antes do envio, se a caixa
estiver marcada; senhas e chaves reconhecidas, sempre. Nomes de pessoas e endereços **não** são
reconhecidos: leia a prévia.

O custo máximo supõe que cada resposta chegue ao limite de 32 mil tokens, com o preço de pico da tabela
do `featherbox_kit.ai_cost`. É estimativa: os tokens da entrada são contados por aproximação.

## O que a citação prova

A IA precisa copiar um trecho do documento para cada ponto. O programa procura esse trecho na página
citada, no texto original:

- **achou:** a página vira um link que a mostra como imagem, com o trecho em amarelo;
- **não achou:** o ponto aparece com "Sem prova", e a citação, com "não conferida" e o motivo.

Isso prova que o trecho **existe** naquela página. **Não prova** que a IA o entendeu, que ele sustenta o
ponto nem que nada importante ficou de fora. O texto corrido do resumo não tem citação: só os números
dele são conferidos. Confira prazos e valores no original.

Numa pergunta, vão as páginas que têm as palavras dela, as que você escolher ou o documento inteiro.
Sinônimos não são achados ("penalidade" não acha "multa"), e a resposta só vale para as páginas
enviadas.

## Limites

- 20 MB por arquivo ou download; 2.000 páginas e 3 milhões de caracteres no PDF; 200 mil caracteres em
  HTML e texto. O que passar fica de fora, com aviso.
- Pergunta: até 1 milhão de caracteres de documento por pedido.
- OCR: erra em página torta, manchada ou manuscrita e não avisa onde; colunas lado a lado podem sair na
  mesma linha. Citação de página de OCR é conferida com o texto reconhecido, e a página abre sem destaque.
- Tabela colada como figura no meio de uma página com texto pode não ser percebida.
- Links: 5 redirecionamentos e 60 s de download. HTML e texto não têm página: a citação diz a parte.
- Não abre PDF com senha, nem página que depende de JavaScript ou login. Alguns sites recusam programas
  (HTTP 403); nesse caso, salve a página em PDF.
- O conteúdo do documento vai para a IA como dado, não como instrução. Isso reduz, mas não elimina, o
  risco de um documento tentar mandar na IA; a resposta nunca é executada nem vira link.

## Guardar para continuar depois

Trocar de arquivo ou fechar com partes já respondidas e não salvas mostra um aviso, que oferece "Salvar
andamento". Esse arquivo só é gravado quando você pede e tem trechos do documento **sem máscara**. "Abrir
andamento" traz as partes de volta, no mesmo documento, e só o que falta é pedido, com a própria prévia. É
o mesmo arquivo do `--andamento` da linha de comando. Se o resumo incluía páginas digitalizadas, faça o OCR
antes de abrir. O resumo único da junção não vai no andamento: use Salvar.

Um resumo com parte faltando diz isso na tela, na cópia e no arquivo, que se chama `resumo-parcial-…md`.

**Saída (`output_type`):** `texto`, `arquivo:md` (área temporária; use Salvar).

**Parâmetros pré-configuráveis:** `url`, `foco` e `pergunta` (só preenchem a tela).

**Dependências:** `pypdfium2` (Apache-2.0 ou BSD-3-Clause) lê e desenha o PDF, num processo separado;
`rapidocr` (Apache-2.0), `onnxruntime` (MIT) e `numpy` (BSD-3-Clause) fazem o OCR; `pillow` (MIT-CMU)
trata as imagens; `httpx` (BSD-3-Clause) acessa o link e a DeepSeek; `pypdf` (BSD-3-Clause) e
`cryptography` (Apache-2.0 ou BSD-3-Clause) só servem à função antiga `logic.extract_pdf`.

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

A lógica não usa Qt e recebe a IA por parâmetro: qualquer objeto com o método `chat` serve. O exemplo
usa um documento montado à mão e respostas de mentira:

```python
import asyncio
import json

from featherbox_kit.ai import ChatResult, Usage
from pdf_summary.digest import digest, prepare_digest
from pdf_summary.pages import Document, PageText


class MinhaIA:
    async def chat(self, messages, *, model=None, json_mode=False, **options):
        # Troque por uma chamada à sua IA. Em falha, levante featherbox_kit.ai.AIError.
        ponto = {
            "tipo": "prazos_e_datas",
            "texto": "As inscrições terminam em 10/01.",
            "citacoes": [{"pagina": 2, "trecho": "Inscrições abertas até 10/01"}],
        }
        resposta = {"titulo": "Edital", "resumo": "Seleção.", "pontos": [ponto]}
        return ChatResult(json.dumps(resposta), usage=Usage(300, 40, 340))


async def main():
    paginas = (
        PageText(1, "Edital de seleção.", "texto"),
        PageText(2, "Inscrições abertas até 10/01, pelo site.", "texto"),
    )
    pedido = prepare_digest(Document("edital.pdf", paginas, paged=True), "prazos")
    previa = pedido.preview()
    print(previa.requests, "pedido(s). Vai sair:", previa.text)  # mostre e pergunte antes
    resumo = await digest(MinhaIA(), None, pedido)
    (ponto,) = resumo.parts[0].points
    print(ponto.text, "->", ponto.citations[0].place)
    assert ponto.proven and ponto.citations[0].page == 2
    assert resumo.complete and resumo.usage.total_tokens == 340


asyncio.run(main())
```

O segundo argumento de `digest` é o nome do modelo; `None` usa o padrão do cliente. Guarde o `pedido`:
depois de erro ou cancelamento, `assemble(pedido)` devolve o que chegou, e outro `digest` com ele só
pede o que falta.

- `source.read_path(caminho)` lê PDF, HTML ou texto; `source.read_download` recebe o que
  `await fetch.fetch(url)` devolve. O PDF abre outro processo: o seu programa precisa da guarda
  `if __name__ == "__main__":`.
- `pages.read_scans` faz o OCR; `pages.render_page` desenha a página com o trecho em destaque.
- `merge.prepare_merge` e `merge.merge` juntam as partes; `questions.prepare_question` e
  `questions.answer` respondem. Todo pedido tem `preview()`.
- `spending.Limited(cliente)` limita o tamanho das respostas, e `spending.highest_cost` diz o custo máximo.
- `logic.summarize` e `logic.run` continuam para quem já os usa, mas **enviam sem prévia**, em quantos
  pedidos forem precisos.

Pela linha de comando, com a chave na variável de ambiente `DEEPSEEK_API_KEY`:

```text
python -m pdf_summary.cli edital.pdf --foco "prazos e requisitos" --saida resumo.md
python -m pdf_summary.cli edital.pdf --ocr --juntar --andamento edital.json
python -m pdf_summary.cli edital.pdf --pergunta "Qual é a multa?" --paginas 3,10-14
python -m pdf_summary.cli --url https://exemplo.com/artigo --ver-envio
python -m pdf_summary.cli edital.pdf --so-texto
```

Antes de cada envio, o terminal mostra o texto exato, o número de pedidos e o custo máximo, e pergunta.
`--sim` envia sem perguntar, para scripts; sem terminal e sem `--sim`, nada sai. `--ver-envio` só mostra,
e `--so-texto` só extrai: os dois dispensam a chave. `--sem-mascara` deixa ir os dados pessoais.

`--andamento` guarda cada parte assim que chega e, na próxima vez, só pede o que falta. O arquivo tem
trechos do documento sem máscara. Ctrl+C também entrega as partes que já chegaram.

`-` lê da entrada padrão (e aí só com `--sim`, `--ver-envio` ou `--so-texto`). O resultado sai na saída
padrão ou em `--saida`; prévia, avisos, tokens e erros, no stderr. Se faltar uma parte, sai o resultado
parcial com código 1. `--modelo` troca o modelo e `--uso` mostra os tokens. Um arquivo existente só é
trocado com `--substituir`. `DEEPSEEK_BASE_URL` muda o endereço da API.

A tela, com os requisitos dela instalados, abre com `python -m pdf_summary.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/pdf_summary
```

Usam PDF gerado na hora, DNS e HTTP simulados, uma IA falsa e um servidor local no lugar da DeepSeek; nenhuma chave real
é necessária.
