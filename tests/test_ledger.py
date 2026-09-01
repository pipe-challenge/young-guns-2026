import threading

import pytest

from ledger import CreditLedger, CreditResult, InvalidCreditError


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


def test_concurrent_duplicate_threads_credit_once(ledger):
    """Item 3 do README: mesmo event_id em várias threads => 1 crédito."""
    threads = 8
    barrier = threading.Barrier(threads)
    results: list[CreditResult] = []
    lock = threading.Lock()

    def worker():
        barrier.wait()  # maximiza a chance de corrida real
        result = ledger.apply_credit("evt-dup", "acc-1", 1000)
        with lock:
            results.append(result)

    runners = [threading.Thread(target=worker) for _ in range(threads)]
    for t in runners:
        t.start()
    for t in runners:
        t.join()

    assert sum(1 for r in results if r.applied) == 1
    assert ledger.balance("acc-1") == 1000


def test_concurrent_instances_same_database_credit_once(database_path):
    """Item 4 do README: 2 instâncias no mesmo arquivo => 1 crédito."""
    instances = 4
    ledger_a = CreditLedger(database_path)
    ledger_b = CreditLedger(database_path)
    ledgers = [ledger_a, ledger_b] * (instances // 2)
    barrier = threading.Barrier(instances)
    lock = threading.Lock()
    applied_count = 0

    def worker(ledger):
        nonlocal applied_count
        barrier.wait()
        result = ledger.apply_credit("evt-multi", "acc-1", 1000)
        with lock:
            if result.applied:
                applied_count += 1

    runners = [
        threading.Thread(target=worker, args=(ledgers[i],))
        for i in range(instances)
    ]
    for t in runners:
        t.start()
    for t in runners:
        t.join()

    assert applied_count == 1
    final = CreditLedger(database_path)
    assert final.balance("acc-1") == 1000


def test_invalid_input_raises_and_changes_nothing(database_path):
    """Item 5 do README: input inválido levanta InvalidCreditError."""
    ledger = CreditLedger(database_path)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -500)

    assert ledger.balance("acc-1") == 0

    # event_id recusado ainda pode ser usado num evento válido depois.
    result = ledger.apply_credit("evt-1", "acc-1", 1000)
    assert result.applied is True
    assert result.balance_cents == 1000


def test_distinct_events_concurrent_both_credit(ledger):
    """Item 6 do README: eventos distintos em paralelo => os dois creditam."""
    threads = 8
    barrier = threading.Barrier(threads)
    lock = threading.Lock()
    applied_count = 0

    def worker(index):
        nonlocal applied_count
        barrier.wait()
        result = ledger.apply_credit(f"evt-{index}", "acc-1", 100)
        with lock:
            if result.applied:
                applied_count += 1

    runners = [
        threading.Thread(target=worker, args=(i,)) for i in range(threads)
    ]
    for t in runners:
        t.start()
    for t in runners:
        t.join()

    assert applied_count == threads
    assert ledger.balance("acc-1") == 100 * threads
