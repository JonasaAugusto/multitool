"""HTTPS validado pelo repositório de certificados do sistema.

Antivírus e proxies que inspecionam HTTPS assinam as conexões com uma autoridade instalada no
Windows, que não está no pacote `certifi` usado por padrão por httpx, httplib2 e requests. A
verificação continua obrigatória: só muda quem decide em quais autoridades confiar.
"""

from __future__ import annotations

import ssl
import sys


def use_system_certificates() -> None:
    """Faz todo contexto TLS criado a partir daqui verificar pelo sistema. Idempotente.

    Vale para o núcleo, as ferramentas e as bibliotecas de terceiros do processo. Serve só ao
    lado cliente: o app não abre servidores TLS.
    """
    import truststore  # só aqui: carregá-lo custa cerca de 50 ms, e a abertura não usa a rede

    if ssl.SSLContext is truststore.SSLContext:
        return
    if "urllib3" in sys.modules or "requests" in sys.modules:
        # Já importados: o truststore também atualiza as referências que eles guardaram.
        truststore.inject_into_ssl()
    else:
        # inject_into_ssl() importaria o requests só para ajustá-lo, pesando a inicialização.
        # Quem for importado depois já recebe a classe substituída.
        ssl.SSLContext = truststore.SSLContext
