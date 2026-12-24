# Paleta de um site (`paleta_site`)

Extrai cores, fontes e variáveis de cor do HTML e do CSS de uma página pública, como referência de
design, e mostra qual cor é o fundo, o texto e o destaque.

- **Dependências:** `httpx` (BSD), em `requirements.txt`.
- **Entrada:** um endereço `http(s)`.
- **Saída (`output_type`):** `texto` (tabelas na tela), `arquivo:json` e `arquivo:css` (botão
  **Gerar arquivo**, depois **Salvar**).
- **Parâmetros pré-configuráveis:** `url` (só preenche o campo; a busca depende do clique).

## O que é lido

Blocos `<style>`, atributos `style`, folhas `<link rel="stylesheet">` e `@import`, a meta
`theme-color` e links do Google Fonts. Cores em hexadecimal, nomes CSS, `rgb()`, `hsl()`,
`oklab()` e `oklch()` (convertidas para hexadecimal sRGB). A contagem é de ocorrências no CSS, não
da área pintada na tela, e inclui regras que a página talvez não use.

Não são vistos: estilos criados por JavaScript, cores dentro de imagens/SVG, `lab()`, `lch()`,
`color()` e `color-mix()`.

## Papel das cores

Fundo, texto e destaque saem de uma regra local, sem IA, e só apontam para cores extraídas da
página. Os indícios, em ordem:

1. fundo e texto: `body`, depois `html` ou `:root`;
2. variáveis da página inteira com nome de papel (`--bg`, `--text`, `--primary`…);
3. destaque: cor dos links, fundo dos botões e `accent-color`;
4. contagem: só quando uma cor aparece ao menos duas vezes, sem empate, e soma um terço dos usos.

O destaque precisa ser uma cor viva e diferente do fundo e do texto. Sai como **provável** o que vem
só do nome de uma variável ou da contagem, e também quando os indícios divergem. Sem indício
suficiente, o papel aparece como **não identificado**: nenhuma cor padrão do navegador é presumida.

Ficam fora dos indícios as regras que não valem sempre (tema escuro, largura de tela, impressão,
animação, `body.classe`) e os degradês. Classes utilitárias, como `<body class="bg-white">`, não são
ligadas ao elemento; nesses sites o papel costuma ficar provável ou não identificado.

No JSON, os papéis ficam em `roles` (`name`, `color`, `reason`, `sure`). No CSS, em `--papel-fundo`,
`--papel-texto` e `--papel-destaque`, só os identificados.

## Segurança

- Só `http`/`https`, sem usuário e senha no endereço; nenhum JavaScript é executado.
- O nome é resolvido uma vez, todos os IPs precisam ser públicos (localhost, redes privadas,
  link-local, metadados de nuvem e túneis IPv6 são recusados) e a conexão vai para o IP validado,
  com `Host` e certificado do nome original. Cada redirecionamento e cada folha de estilo passam
  pela mesma checagem, que é a de `featherbox_kit.net`, comum a outras ferramentas.
- Limites: 2 MB de HTML, 1 MB por folha, 6 MB no total, 15 folhas, 5 redirecionamentos, 10 s por
  operação de rede e 30 s para os downloads. Compressão `gzip`/`deflate` descompactada com limite.
- Proxies do sistema são ignorados (um proxy resolveria o nome por conta própria): em redes que
  só saem por proxy a ferramenta não funciona.
- Alguns sites recusam clientes automáticos (HTTP 403).

## Usar em outro projeto

A análise de HTML e CSS usa só a biblioteca padrão, sem rede e sem Qt:

```python
from paleta_site import logic

pagina = """
<title>Loja</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">
<style>:root { --marca: #36f } h1 { color: var(--marca); font-family: Inter, serif }</style>
"""
paleta = logic.analyze_html(pagina)
assert paleta.colors[0].value == "#3366ff"
assert paleta.fonts[0].name == "Inter" and paleta.fonts[0].google
assert paleta.variables == [("--marca", "#3366ff")]
fundo, texto, destaque = paleta.roles
assert fundo.color == ""  # a página não diz a cor de fundo
assert destaque.color == "#3366ff" and not destaque.sure  # provável: variável --marca
print(logic.to_css(paleta).decode())
print(paleta.warnings)  # a folha do Google não foi baixada
```

`logic.analyze([css, outro_css])` recebe só CSS. `logic.to_json`, `logic.to_css` e `logic.to_text`
exportam o resultado.

Para baixar a página e as folhas dela, com as proteções acima:

```text
from featherbox_kit.net import NetError
from paleta_site import fetch

try:
    paleta = await fetch.extract("https://exemplo.com")
except NetError as erro:
    print(erro)  # mensagem em português, pronta para mostrar
```

`paleta.warnings` traz as folhas que falharam e o aviso de resultado parcial por tempo esgotado.

Pela linha de comando:

```text
python -m paleta_site.cli https://exemplo.com
python -m paleta_site.cli https://exemplo.com --formato css --saida tokens.css
python -m paleta_site.cli --arquivo pagina.html --formato json
```

`--arquivo` analisa um HTML ou CSS deste computador (`-` lê da entrada padrão) e não usa a rede; as
folhas externas só são contadas em um aviso. O resultado sai na saída padrão ou em `--saida`; avisos
e erros, no stderr. Um arquivo existente só é trocado com `--substituir`.

A tela, com os requisitos dela instalados, abre com `python -m paleta_site.ui`.

## Testes

```
.venv\Scripts\python.exe -m pytest featherbox/tools/paleta_site
```

DNS e HTTP são simulados, ou o HTTP vem de um servidor local; nenhum teste usa a internet.
