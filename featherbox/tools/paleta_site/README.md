# Paleta de um site (`paleta_site`)

Extrai cores, fontes e variáveis de cor do HTML e do CSS de uma página pública, como referência de
design.

- **Dependências:** nenhuma além do núcleo.
- **Entrada:** um endereço `http(s)`.
- **Saída (`output_type`):** `texto` (tabelas na tela), `arquivo:json` e `arquivo:css` (botão
  **Gerar arquivo**, depois **Salvar**).
- **Parâmetros pré-configuráveis:** `url` (só preenche o campo; a busca depende do clique).
- **Reuso fora do app:** `await fetch.extract("https://exemplo.com")` devolve `logic.Palette`;
  `logic.analyze([css])` funciona sem rede. Nenhum dos dois usa Qt.

## O que é lido

Blocos `<style>`, atributos `style`, folhas `<link rel="stylesheet">` e `@import`, a meta
`theme-color` e links do Google Fonts. Cores em hexadecimal, nomes CSS, `rgb()`, `hsl()`,
`oklab()` e `oklch()` (convertidas para hexadecimal sRGB). A contagem é de ocorrências no CSS, não
da área pintada na tela, e inclui regras que a página talvez não use.

Não são vistos: estilos criados por JavaScript, cores dentro de imagens/SVG, `lab()`, `lch()`,
`color()` e `color-mix()`.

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
