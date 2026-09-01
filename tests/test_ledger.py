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


def test_duplicate_event_concurrently_is_applied_only_once(database_path):
    ledger = CreditLedger(database_path)
    results = []

    def apply_same_event():
        result = ledger.apply_credit("evt-concurrent", "acc-1", 1000)
        results.append(result)

    threads = [threading.Thread(target=apply_same_event) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert sum(result.applied for result in results) == 1
    assert ledger.balance("acc-1") == 1000


def test_invalid_credit_does_not_change_balance_or_consume_event_id(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-invalid", "acc-1", 0)

    assert ledger.balance("acc-1") == 0

    result = ledger.apply_credit("evt-invalid", "acc-1", 1000)

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000


def test_duplicate_event_across_two_ledgers_is_applied_only_once(database_path):
    ledger_a = CreditLedger(database_path)
    ledger_b = CreditLedger(database_path)
    results = []

    def apply_credit(ledger):
        result = ledger.apply_credit("evt-shared", "acc-1", 1000)
        results.append(result)

    thread_a = threading.Thread(target=apply_credit, args=(ledger_a,))
    thread_b = threading.Thread(target=apply_credit, args=(ledger_b,))

    thread_a.start()
    thread_b.start()

    thread_a.join()
    thread_b.join()

    assert sum(result.applied for result in results) == 1
    assert ledger_a.balance("acc-1") == 1000
