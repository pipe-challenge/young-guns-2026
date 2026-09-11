import pytest
from ledger import CreditLedger, InvalidCreditError


def test_invalid_credit_inputs_raise_error(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -100)