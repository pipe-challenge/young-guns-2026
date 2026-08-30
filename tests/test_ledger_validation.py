import pytest

from ledger import InvalidCreditError


@pytest.mark.parametrize(
    "event_id, account_id, amount_cents",
    [
        ("", "acc-1", 1000),
        ("evt-1", "", 1000),
        ("evt-1", "acc-1", 0),
        ("evt-1", "acc-1", -1),
    ],
)
def test_invalid_credit_is_rejected_without_changing_balance(
    ledger, event_id, account_id, amount_cents
):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)

    assert ledger.balance("acc-1") == 0


def test_rejected_event_can_be_applied_later_with_valid_data(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-retry", "acc-1", 0)

    result = ledger.apply_credit("evt-retry", "acc-1", 1000)

    assert result.applied is True
    assert result.balance_cents == 1000
