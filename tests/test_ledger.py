import threading
from concurrent.futures import ThreadPoolExecutor

from ledger import CreditLedger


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


def test_same_event_in_concurrent_threads_of_one_worker_credits_once(ledger):
    start_together = threading.Barrier(3)

    def apply_same_event(_):
        start_together.wait()  # hold the three threads until they are ready
        return ledger.apply_credit("evt-1", "acc-1", 1000)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(apply_same_event, range(3)))

    assert [result.applied for result in results].count(True) == 1
    assert all(result.balance_cents == 1000 for result in results)
    assert ledger.balance("acc-1") == 1000


def test_same_event_in_parallel_threads_credits_only_once(database_path):
    start_together = threading.Barrier(3)

    def apply_same_event(_):
        ledger = CreditLedger(database_path)  # each thread is its own worker
        start_together.wait()  # hold the three threads until they are ready
        return ledger.apply_credit("evt-1", "acc-1", 1000)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(apply_same_event, range(3)))

    assert [result.applied for result in results].count(True) == 1
    assert all(result.balance_cents == 1000 for result in results)
    assert CreditLedger(database_path).balance("acc-1") == 1000


def test_different_events_in_parallel_all_get_credited(database_path):
    event_ids = ["evt-1", "evt-2", "evt-3", "evt-4"]
    amount_cents = 250
    workers = [CreditLedger(database_path) for _ in event_ids]  # one worker per event
    start_together = threading.Barrier(len(event_ids))

    def apply_event(index):
        start_together.wait()  # hold the four threads until they are ready
        return workers[index].apply_credit(event_ids[index], "acc-1", amount_cents)

    with ThreadPoolExecutor(max_workers=len(event_ids)) as pool:
        results = list(pool.map(apply_event, range(len(event_ids))))

    assert all(result.applied for result in results)

    # the first worker needs to see the credits applied by the other three
    assert workers[0].balance("acc-1") == len(event_ids) * amount_cents
