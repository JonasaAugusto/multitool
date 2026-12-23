"""Nome antigo dos diálogos, que agora moram em ``featherbox_kit.qt.dialogs``.

É o mesmo módulo, não uma cópia: trocar um atributo aqui, como
fazem os testes, atinge o código real.
"""

import sys

import featherbox_kit.qt.dialogs as _kit

sys.modules[__name__] = _kit
