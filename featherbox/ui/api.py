"""API de interface das ferramentas, que agora mora em ``featherbox_kit.qt.widgets``.

É o mesmo módulo, não uma cópia: trocar um atributo aqui, como
fazem os testes, atinge o código real.
"""

import sys

import featherbox_kit.qt.widgets as _kit

sys.modules[__name__] = _kit
