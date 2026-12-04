# Favicons e ícones (`favicon_maker`)

A partir de uma imagem (PNG, JPG, WEBP, BMP, GIF, TIFF ou SVG), gera um ZIP pronto para um site,
totalmente offline:

| Arquivo | Uso |
|---|---|
| `favicon.ico` (16, 32, 48) | navegadores |
| `favicon-16x16/32x32/48x48/96x96.png` | navegadores |
| `apple-touch-icon.png` (180, opaco) | iOS |
| `android-chrome-192x192/512x512.png` | Android / PWA |
| `maskable-icon-512x512.png` | ícone adaptável (área segura) |
| `mstile-150x150.png` | Windows (blocos) |
| `app.ico` (16 a 256) | programas para Windows |
| `site.webmanifest`, `head.html` | manifesto e trecho HTML |

Os caminhos do manifesto e do HTML supõem os arquivos na raiz do site (`/`).

- **Opções:** enquadrar a imagem inteira ou recortar o centro; margem; fundo transparente ou
  pintado; cor de fundo dos ícones opacos; cor do tema; nome do site.
- **Recomendado:** imagem quadrada de 512 px ou mais (o app avisa quando não for).
- **SVG:** é desenhado pelo Qt, que suporta o perfil SVG Tiny; filtros e efeitos avançados podem
  sair diferentes do navegador.
- **Saída (`output_type`):** `arquivo:zip` (use Salvar) e `texto` (trecho HTML).
- **Parâmetros pré-configuráveis:** `nome`.
- **Dependências:** `Pillow` (MIT-CMU), em `requirements.txt`; extra `pip install .[favicon_maker]`.
- **Reuso fora do app:** `logic.generate(Path("logo.png")).data` (bytes do ZIP).
