# Paleta de cores (`color_palette`)

Extrai as cores principais de uma foto ou print e mostra os códigos hexadecimais com o percentual
de cada uma. Tudo offline.

- **Entrada:** arquivo de imagem (PNG, JPG, WEBP, BMP, GIF, TIFF) ou imagem colada da área de
  transferência; quantidade de cores (2 a 16) e diferença mínima entre elas.
- **Como escolhe:** amostra a imagem sem misturar pixels, agrupa tons quase idênticos e escolhe,
  das mais frequentes às menos, cores **que existem na imagem** e sejam distintas entre si.
  Pixels transparentes são ignorados; em GIF animado vale o primeiro quadro.
- **Saída (`output_type`):** `texto` (copiar), `arquivo:css`, `arquivo:json`, `arquivo:png`
  (gerados sob pedido; use Salvar). Há também exportação `.txt`.
- **Parâmetros pré-configuráveis:** `cores`.
- **Dependências:** `Pillow` (MIT-CMU), em `requirements.txt`; extra `pip install .[color_palette]`.
- **Reuso fora do app:** `logic.extract(Path("print.png"), 6).swatches[0].hex`.
