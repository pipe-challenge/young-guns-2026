import multiprocessing
import sqlite3
import threading

import pytest

from ledger import CreditLedger, InvalidCreditError, SQLITE_INTEGER_MAX


def _apply_credit_in_process(database_path, event_id, account_id, amount_cents, barrier, result_queue):
    ledger = CreditLedger(database_path)
    barrier.wait()
    result = ledger.apply_credit(event_id, account_id, amount_cents)
    result_queue.put(result.applied)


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


def test_credit_above_sqlite_integer_limit_is_rejected_without_reserving_event(database_path):
    ledger = CreditLedger(database_path)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-too-large", "acc-1", SQLITE_INTEGER_MAX + 1)

    result = ledger.apply_credit("evt-too-large", "acc-1", 100)

    assert result.applied is True
    assert ledger.balance("acc-1") == 100


def test_concurrent_duplicate_event_across_processes(database_path):
    context = multiprocessing.get_context("spawn")
    process_count = 2
    barrier = context.Barrier(process_count)
    result_queue = context.Queue()
    processes = [
        context.Process(
            target=_apply_credit_in_process,
            args=(database_path, "evt-process", "acc-process", 1000, barrier, result_queue),
        )
        for _ in range(process_count)
    ]

    for process in processes:
        process.start()
    for process in processes:
        process.join()

    assert all(process.exitcode == 0 for process in processes)
    assert sum(result_queue.get() for _ in processes) == 1
    assert CreditLedger(database_path).balance("acc-process") == 1000

    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM applied_events").fetchone()[0] == 1


def test_concurrent_duplicate_events_in_threads(ledger):
    thread_count = 10
    barrier = threading.Barrier(thread_count)
    results = []

    def worker():
        barrier.wait()
        res = ledger.apply_credit("evt-concurrent-thread", "acc-thread", 1000)
        results.append(res)

    threads = [threading.Thread(target=worker) for _ in range(thread_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    applied_count = sum(1 for r in results if r.applied)
    ignored_count = sum(1 for r in results if not r.applied)

    assert applied_count == 1
    assert ignored_count == thread_count - 1
    assert ledger.balance("acc-thread") == 1000
