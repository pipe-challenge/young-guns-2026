import threading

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


def test_invalid_event_does_not_persist_and_can_be_retried(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -50)

    assert ledger.balance("acc-1") == 0

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000


def test_duplicate_event_is_applied_only_once_under_concurrency(database_path):
    ledger = CreditLedger(database_path)
    results: list = []
    errors: list = []

    def apply_same_event():
        try:
            results.append(ledger.apply_credit("evt-1", "acc-1", 1000))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=apply_same_event) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert sum(1 for result in results if result.applied) == 1
    assert all(result.balance_cents == 1000 for result in results)
    assert ledger.balance("acc-1") == 1000


def test_two_ledgers_same_database_apply_duplicate_once(database_path):
    first = CreditLedger(database_path)
    second = CreditLedger(database_path)
    results: list = []

    def apply_with(ledger):
        results.append(ledger.apply_credit("evt-1", "acc-1", 1000))

    threads = [
        threading.Thread(target=apply_with, args=(first,)),
        threading.Thread(target=apply_with, args=(second,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(1 for result in results if result.applied) == 1
    assert first.balance("acc-1") == 1000
    assert second.balance("acc-1") == 1000
