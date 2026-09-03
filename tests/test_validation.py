import pytest
from ledger import CreditLedger, InvalidCreditError


def test_empty_event_id_raises_invalid_credit_error(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)
    assert ledger.balance("acc-1") == 0


def test_empty_account_id_raises_invalid_credit_error(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)


def test_zero_or_negative_amount_raises_invalid_credit_error(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-2", "acc-1", -500)
    assert ledger.balance("acc-1") == 0


def test_rejected_event_can_be_used_later_in_valid_event(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-retry", "acc-1", 0)

    result = ledger.apply_credit("evt-retry", "acc-1", 1000)
    assert result.applied is True
    assert result.balance_cents == 1000
    assert ledger.balance("acc-1") == 1000
