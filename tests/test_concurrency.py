"""Cobre os itens 3, 4 e 6 do README: o mesmo evento chegando ao mesmo tempo
(em threads, em duas instâncias e em dois processos) credita uma vez só, e
eventos diferentes em paralelo continuam somando.
"""

import multiprocessing
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from ledger import CreditLedger

THREADS = 10


def run_in_parallel(workers):
    """Roda cada função em uma thread; a Barrier libera todas no mesmo instante,
    para que a disputa pelo mesmo evento aconteça de verdade."""
    barrier = threading.Barrier(len(workers), timeout=5)

    def run(worker):
        barrier.wait()
        return worker()

    with ThreadPoolExecutor(max_workers=len(workers)) as pool:
        return list(pool.map(run, workers))


def test_same_event_in_parallel_threads_is_applied_once(ledger):
    workers = [partial(ledger.apply_credit, "evt-1", "acc-1", 1000)] * THREADS

    results = run_in_parallel(workers)

    assert sum(result.applied for result in results) == 1
    assert ledger.balance("acc-1") == 1000


def test_same_event_in_two_instances_sharing_the_database(database_path):
    # Dois workers em produção = duas instâncias apontando para o mesmo arquivo.
    first = CreditLedger(database_path)
    second = CreditLedger(database_path)

    results = run_in_parallel(
        [
            partial(first.apply_credit, "evt-1", "acc-1", 1000),
            partial(second.apply_credit, "evt-1", "acc-1", 1000),
        ]
    )

    assert sum(result.applied for result in results) == 1
    assert first.balance("acc-1") == 1000
    assert second.balance("acc-1") == 1000


def test_different_events_in_parallel_all_accumulate(ledger):
    # Garante que a correção não bloqueia demais: eventos distintos somam.
    workers = [
        partial(ledger.apply_credit, f"evt-{i}", "acc-1", 100) for i in range(THREADS)
    ]

    results = run_in_parallel(workers)

    assert all(result.applied for result in results)
    assert ledger.balance("acc-1") == 100 * THREADS


def _apply_in_another_process(database_path, barrier, results):
    """Roda em um processo separado: memória própria, só o arquivo é compartilhado."""
    ledger = CreditLedger(database_path)
    barrier.wait()
    results.put(ledger.apply_credit("evt-1", "acc-1", 1000).applied)


def test_same_event_in_two_processes_is_applied_once(database_path):
    barrier = multiprocessing.Barrier(2)
    results = multiprocessing.Queue()
    processes = [
        multiprocessing.Process(
            target=_apply_in_another_process, args=(database_path, barrier, results)
        )
        for _ in range(2)
    ]

    for process in processes:
        process.start()
    applied = [results.get(timeout=10) for _ in processes]
    for process in processes:
        process.join()

    assert applied.count(True) == 1
    assert CreditLedger(database_path).balance("acc-1") == 1000
