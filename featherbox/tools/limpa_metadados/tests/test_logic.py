"""Testes do contrato da limpeza: relatório, nomes, tipos aceitos e proteção do original."""

from pathlib import Path

import pytest

from .. import logic
from ..report import MAX_DETAIL, CleanError, Finding, NeedsConsent


def test_suggested_name():
    assert logic.suggested_name(Path("pasta/foto.jpg")) == "foto-sem-metadados.jpg"
    assert logic.suggested_name(Path("viagem.2024.PNG")) == "viagem.2024-sem-metadados.PNG"


def test_finding_detail_is_short_and_has_no_control_characters():
    assert Finding("Autor", "Fulana\r\n\x1b[31m\u202eTeste\x00").detail == "Fulana [31m Teste"
    long = Finding("Comentário", "a" * 5000).detail
    assert len(long) == MAX_DETAIL and long.endswith("…")


def test_consent_is_a_clean_error_with_the_reason():
    with pytest.raises(CleanError, match="assinatura") as caught:
        raise NeedsConsent("A assinatura digital será perdida.")
    assert isinstance(caught.value, NeedsConsent)
    assert caught.value.reason == "A assinatura digital será perdida."
