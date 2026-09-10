"""Idempotência sob concorrência: mesmas threads, mesmo arquivo, instâncias diferentes.

Estes testes falham no código original, onde a deduplicação vivia num `set` em
memória — por isso a `Barrier`: sem ela as threads podem serializar por acaso e o
teste passaria mesmo com o bug.
"""

import threading

from ledger import CreditLedger


def run_in_parallel(target, count):
    """Dispara `count` threads e só as libera quando todas estiverem prontas."""
    barrier = threading.Barrier(count)

    def worker(index):
        barrier.wait()
        target(index)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def test_same_event_in_parallel_credits_once(ledger):
    run_in_parallel(lambda _: ledger.apply_credit("evt-1", "acc-1", 1000), count=8)

    assert ledger.balance("acc-1") == 1000


def test_same_event_in_parallel_reports_a_single_applied(ledger):
    results = []
    lock = threading.Lock()

    def credit(_):
        result = ledger.apply_credit("evt-1", "acc-1", 1000)
        with lock:
            results.append(result.applied)

    run_in_parallel(credit, count=8)

    assert results.count(True) == 1
    assert results.count(False) == 7


def test_different_events_in_parallel_all_apply(ledger):
    run_in_parallel(
        lambda index: ledger.apply_credit(f"evt-{index}", "acc-1", 100),
        count=8,
    )

    assert ledger.balance("acc-1") == 800


def test_separate_instances_on_same_database_credit_once(database_path):
    instances = [CreditLedger(database_path) for _ in range(4)]

    run_in_parallel(
        lambda index: instances[index].apply_credit("evt-1", "acc-1", 1000),
        count=len(instances),
    )

    assert instances[0].balance("acc-1") == 1000
