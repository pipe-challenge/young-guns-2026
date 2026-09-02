"""Validação de input (requisito 5 do README).

Estes testes falham no código original: `InvalidCreditError` está definida em
`ledger.py` mas nunca é levantada, então um evento inválido é gravado e chega
a mexer no saldo.
"""

import pytest

from ledger import InvalidCreditError


@pytest.mark.parametrize(
    "event_id, account_id, amount_cents",
    [
        ("", "acc-1", 1000),
        ("evt-1", "", 1000),
        ("evt-1", "acc-1", 0),
        ("evt-1", "acc-1", -1000),
    ],
)
def test_invalid_event_raises(ledger, event_id, account_id, amount_cents):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)


def test_invalid_event_does_not_change_balance(ledger):
    ledger.apply_credit("evt-1", "acc-1", 1000)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-2", "acc-1", -500)

    assert ledger.balance("acc-1") == 1000


def test_rejected_event_id_can_be_reused(ledger):
    """Evento recusado não é gravado, então o `event_id` continua disponível."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -1000)

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000
