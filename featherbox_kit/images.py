"""Formatos de imagem aceitos. Use em todo ``Image.open`` de arquivo que veio de fora.

Sem ``formats``, o Pillow escolhe o leitor pelo conteúdo, qualquer que seja a extensão, e alguns
leitores chamam programas externos. Este módulo não importa o Pillow.
"""

from __future__ import annotations

# "JPEG" inclui o MPO das fotos de celular; os animados entram pelo mesmo leitor dos parados.
FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "GIF", "TIFF")
HINT = "O arquivo precisa ser PNG, JPEG, WebP, BMP, GIF ou TIFF e estar inteiro."
