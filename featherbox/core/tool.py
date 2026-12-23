"""Nome antigo do contrato de serviço, que agora mora em ``featherbox_kit.service``.

É o mesmo módulo, não uma cópia.
"""

import sys

import featherbox_kit.service as _kit

sys.modules[__name__] = _kit
