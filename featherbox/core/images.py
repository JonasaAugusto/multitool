"""Formatos de imagem aceitos. Use em todo ``Image.open`` de arquivo que veio de fora.

A extensão não basta: sem ``formats``, o Pillow tenta todos os leitores que tem. Este módulo não
importa o Pillow.
"""

# "JPEG" inclui o MPO das fotos de celular; os animados entram pelo mesmo leitor dos parados.
FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "GIF", "TIFF")
HINT = "O arquivo precisa ser PNG, JPEG, WebP, BMP, GIF ou TIFF e estar inteiro."
