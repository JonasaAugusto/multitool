"""Nome antigo dos temas, que agora moram em ``featherbox_kit.qt.theme``.

É o mesmo módulo, não uma cópia: a paleta atual é uma variável global dele, e duas cópias
deixariam o app e as ferramentas com cores diferentes.
"""

import sys

import featherbox_kit.qt.theme as _kit

sys.modules[__name__] = _kit
