"""Cobre o item 5 do README: evento inválido levanta InvalidCreditError,
não altera saldo e não "queima" o event_id."""

import pytest

from ledger import InvalidCreditError


def test_empty_event_id_is_rejected(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)

    assert ledger.balance("acc-1") == 0


def test_empty_account_id_is_rejected(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)


@pytest.mark.parametrize("amount_cents", [0, -1, -1000])
def test_non_positive_amount_is_rejected(ledger, amount_cents):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", amount_cents)

    assert ledger.balance("acc-1") == 0


def test_rejected_event_id_can_be_reused_in_a_valid_event(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000
