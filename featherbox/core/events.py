"""Nome antigo dos eventos, que agora moram em ``featherbox_kit.events``.

É o mesmo módulo, não uma cópia: o despachante definido pelo app vale para todos.
"""

import sys

import featherbox_kit.events as _kit

sys.modules[__name__] = _kit
