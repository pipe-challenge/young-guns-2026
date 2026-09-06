import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from ledger import CreditLedger, InvalidCreditError


def test_applies_credit_once(ledger):
    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert result.balance_cents == 1000
    assert ledger.balance("acc-1") == 1000


def test_different_events_accumulate(ledger):
    ledger.apply_credit("evt-1", "acc-1", 1000)
    ledger.apply_credit("evt-2", "acc-1", 250)

    assert ledger.balance("acc-1") == 1250


def test_accounts_are_independent(ledger):
    ledger.apply_credit("evt-1", "acc-1", 1000)
    ledger.apply_credit("evt-2", "acc-2", 700)

    assert ledger.balance("acc-1") == 1000
    assert ledger.balance("acc-2") == 700


def test_duplicate_event_is_applied_only_once(ledger):
    ledger.apply_credit("evt-1", "acc-1", 1000)
    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is False
    assert ledger.balance("acc-1") == 1000


def test_duplicate_event_is_ignored_after_restart(database_path):
    CreditLedger(database_path).apply_credit("evt-1", "acc-1", 1000)

    restarted = CreditLedger(database_path)
    result = restarted.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is False
    assert restarted.balance("acc-1") == 1000


def test_unknown_account_has_zero_balance(ledger):
    assert ledger.balance("acc-inexistente") == 0


def test_duplicate_event_is_applied_only_once_concurrently(ledger):
    barrier = threading.Barrier(2)

    def apply_credit():
        barrier.wait()
        return ledger.apply_credit("evt-1", "acc-1", 1000)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = [executor.submit(apply_credit) for _ in range(2)]
        results = [future.result() for future in results]

    assert sorted(result.applied for result in results) == [False, True]
    assert ledger.balance("acc-1") == 1000


def test_duplicate_event_is_applied_only_once_across_instances(database_path):
    ledgers = [CreditLedger(database_path), CreditLedger(database_path)]
    barrier = threading.Barrier(2)

    def apply_credit(ledger):
        barrier.wait()
        return ledger.apply_credit("evt-1", "acc-1", 1000)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = [
            executor.submit(apply_credit, ledger) for ledger in ledgers
        ]
        results = [future.result() for future in results]

    assert sorted(result.applied for result in results) == [False, True]
    assert ledgers[0].balance("acc-1") == 1000


@pytest.mark.parametrize(
    ("event_id", "account_id", "amount_cents"),
    [
        ("", "acc-1", 1000),
        ("evt-1", "", 1000),
        ("evt-1", "acc-1", 0),
        ("evt-1", "acc-1", -1),
    ],
)
def test_invalid_credit_is_rejected(
    ledger,
    event_id,
    account_id,
    amount_cents,
):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)

    assert ledger.balance(account_id) == 0


def test_rejected_event_id_can_be_reused(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert result.balance_cents == 1000
