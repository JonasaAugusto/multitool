# Imagens em lote (`image_batch`)

Recorta, redimensiona, aplica marca d'água e converte várias imagens de uma vez, offline.

- **Ordem das operações:** orientação EXIF, recorte, tamanho, marca d'água, formato.
- **Recorte:** por proporção (centralizado) ou cortando pixels de cada borda.
- **Tamanho:** caber em largura x altura (sem ampliar, a menos que marcado), tamanho exato ou
  percentual.
- **Marca d'água:** texto (com contorno para contraste) ou imagem; 9 posições ou repetida;
  opacidade e tamanho relativo à largura.
- **Entrada:** PNG, JPG, WEBP, BMP, TIFF, GIF (imagens animadas são recusadas), até 500 por lote.
- **Saída (`output_type`):** uma imagem, ou `arquivo:zip` para várias, com sufixo `_editado`. Vai
  para a área temporária; use Salvar. **Os originais nunca são alterados**, e o Salvar da tela
  recusa gravar por cima deles. EXIF/GPS não são copiados (só o perfil de cor).
- **Parâmetros pré-configuráveis:** `largura`, `altura`, `formato`, `marca`.
- **Dependências:** `Pillow` (MIT-CMU), em `requirements.txt`; extra `pip install .[image_batch]`.
- **Reuso fora do app:** `logic.process(Path("a.jpg"), logic.Options(resize="fit", width=800))`
  devolve `(nome, bytes)`.
