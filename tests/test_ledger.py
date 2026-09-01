from ledger import CreditLedger, InvalidCreditError
import pytest
import threading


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


def test_invalid_credit_raises_error(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -500)

    assert ledger.balance("acc-1") == 0


def test_concurrent_same_event_applies_only_once(database_path):
    num_threads = 10
    event_id = "evt-race-condition"
    account_id = "acc-concurrency"
    amount_cents = 1000

    results = []
    barrier = threading.Barrier(num_threads)

    def worker():
        ledger = CreditLedger(database_path)
        barrier.wait()
        result = ledger.apply_credit(event_id, account_id, amount_cents)
        results.append(result)

    threads = [threading.Thread(target=worker) for _ in range(num_threads)]

    for t in threads:
        t.start()
    for t in threads:
        t.join()

    applied_count = sum(1 for r in results if r.applied)
    assert applied_count == 1

    ledger = CreditLedger(database_path)
    assert ledger.balance(account_id) == 1000


def test_concurrent_different_events_accumulate_correctly(database_path):
    num_threads = 10
    account_id = "acc-parallel-sum"
    amount_per_event = 100

    barrier = threading.Barrier(num_threads)

    def worker(index):
        ledger = CreditLedger(database_path)
        event_id = f"evt-different-{index}"
        barrier.wait()
        return ledger.apply_credit(event_id, account_id, amount_per_event)

    threads = []

    for i in range(num_threads):
        t = threading.Thread(target=worker, args=(i,))
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    ledger = CreditLedger(database_path)

    assert ledger.balance(account_id) == (num_threads * amount_per_event)
