"""Idempotência sob concorrência (requisitos 3, 4 e 6 do README).

Estes testes falham no código original: lá a idempotência é decidida por um
`set` em memória, lido no começo de `apply_credit` e só atualizado no fim.
Entre esses dois momentos cabe uma conexão SQLite inteira, e nessa janela
outra thread lê o mesmo `set` ainda vazio e credita de novo.
"""

import threading

from ledger import CreditLedger

THREAD_COUNT = 16


def _run_in_parallel(targets):
    """Executa `targets` em threads liberadas todas no mesmo instante."""
    barrier = threading.Barrier(len(targets))
    results = [None] * len(targets)
    errors = []

    def runner(index, target):
        try:
            barrier.wait()
            results[index] = target()
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=runner, args=(index, target))
        for index, target in enumerate(targets)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, f"threads levantaram exceções: {errors!r}"
    return results


def test_same_event_in_parallel_threads_credits_once(ledger):
    """Requisito 3: o mesmo evento em N threads credita uma única vez."""
    targets = [lambda: ledger.apply_credit("evt-1", "acc-1", 1000)] * THREAD_COUNT

    results = _run_in_parallel(targets)

    assert sum(1 for result in results if result.applied) == 1
    assert ledger.balance("acc-1") == 1000


def test_same_event_in_parallel_instances_credits_once(database_path):
    """Requisito 4: vários workers no mesmo arquivo creditam uma única vez."""
    ledgers = [CreditLedger(database_path) for _ in range(THREAD_COUNT)]
    targets = [
        (lambda instance=instance: instance.apply_credit("evt-1", "acc-1", 1000))
        for instance in ledgers
    ]

    results = _run_in_parallel(targets)

    assert sum(1 for result in results if result.applied) == 1
    assert CreditLedger(database_path).balance("acc-1") == 1000


def test_distinct_events_in_parallel_all_credit(ledger):
    """Requisito 6: a correção não pode bloquear crédito legítimo em paralelo."""
    targets = [
        (lambda index=index: ledger.apply_credit(f"evt-{index}", "acc-1", 100))
        for index in range(THREAD_COUNT)
    ]

    results = _run_in_parallel(targets)

    assert all(result.applied for result in results)
    assert ledger.balance("acc-1") == 100 * THREAD_COUNT
