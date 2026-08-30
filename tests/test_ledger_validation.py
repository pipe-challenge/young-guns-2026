import pytest

from ledger import InvalidCreditError


@pytest.mark.parametrize(
    "event_id, account_id, amount_cents, error_message",
    [
        ("", "acc-1", 1000, "event_id não pode ser vazio"),
        ("evt-1", "", 1000, "account_id não pode ser vazio"),
        ("evt-1", "acc-1", 0, "amount_cents deve ser maior que zero"),
        ("evt-1", "acc-1", -1, "amount_cents deve ser maior que zero"),
    ],
)
def test_invalid_credit_is_rejected_without_changing_balance(
    ledger, event_id, account_id, amount_cents, error_message
):
    with pytest.raises(InvalidCreditError) as error:
        ledger.apply_credit(event_id, account_id, amount_cents)

    assert str(error.value) == error_message
    assert ledger.balance("acc-1") == 0


def test_rejected_event_can_be_applied_later_with_valid_data(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-retry", "acc-1", 0)

    result = ledger.apply_credit("evt-retry", "acc-1", 1000)

    assert result.applied is True
    assert result.balance_cents == 1000
