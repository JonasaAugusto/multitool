"""Nome antigo do cliente DeepSeek, que agora mora em ``featherbox_kit.deepseek``.

É o mesmo módulo, não uma cópia: trocar um atributo aqui, como
fazem os testes, atinge o código real.
"""

import sys

import featherbox_kit.deepseek as _kit

sys.modules[__name__] = _kit
