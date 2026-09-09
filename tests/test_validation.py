"""Validação de entrada: evento inválido não credita e não queima o `event_id`."""

import pytest

from ledger import InvalidCreditError


@pytest.mark.parametrize(
    "event_id, account_id, amount_cents",
    [
        ("", "acc-1", 1000),
        ("evt-1", "", 1000),
        ("evt-1", "acc-1", 0),
        ("evt-1", "acc-1", -500),
        ("evt-1", "acc-1", "1000"),
        ("evt-1", "acc-1", 10.5),
        ("evt-1", "acc-1", True),
    ],
)
def test_invalid_event_is_rejected(ledger, event_id, account_id, amount_cents):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)

    assert ledger.balance(account_id) == 0


def test_rejected_event_id_can_be_used_again(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -500)

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000
