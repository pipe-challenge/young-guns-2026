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


CONCURRENT_WORKERS = 8


def _run_concurrently(work, workers=CONCURRENT_WORKERS):
    """Dispara `workers` threads que chamam `work(i)` no mesmo instante.

    A Barrier existe para que as threads não se serializem sozinhas: sem ela,
    a primeira costuma terminar antes da última começar e o teste passa mesmo
    no código com race.
    """
    start = threading.Barrier(workers, timeout=5)
    failures = []

    def target(index):
        try:
            start.wait()
            work(index)
        except Exception as exc:
            failures.append(exc)

    threads = [threading.Thread(target=target, args=(i,)) for i in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not failures, failures


def test_same_event_in_parallel_threads_is_applied_once(ledger):
    """mesmo event_id em N threads credita uma vez só."""
    results = []

    def credit(_index):
        results.append(ledger.apply_credit("evt-1", "acc-1", 1000))

    _run_concurrently(credit)

    assert [r.applied for r in results].count(True) == 1
    assert ledger.balance("acc-1") == 1000


def test_same_event_across_instances_is_applied_once(database_path):
    """N instâncias sobre o mesmo arquivo creditam uma vez só."""
    ledgers = [CreditLedger(database_path) for _ in range(CONCURRENT_WORKERS)]
    results = []

    def credit(index):
        results.append(ledgers[index].apply_credit("evt-1", "acc-1", 1000))

    _run_concurrently(credit)

    assert [r.applied for r in results].count(True) == 1
    assert ledgers[0].balance("acc-1") == 1000


def test_distinct_events_in_parallel_all_apply(ledger):
    """a correção não pode bloquear demais — eventos distintos somam."""
    results = []

    def credit(index):
        results.append(ledger.apply_credit(f"evt-{index}", "acc-1", 1000))

    _run_concurrently(credit)

    assert all(r.applied for r in results)
    assert ledger.balance("acc-1") == CONCURRENT_WORKERS * 1000


@pytest.mark.parametrize(
    "event_id, account_id, amount_cents",
    [
        ("", "acc-1", 1000),
        ("evt-1", "", 1000),
        ("evt-1", "acc-1", 0),
        ("evt-1", "acc-1", -1000),
    ],
)
def test_invalid_event_raises_and_keeps_balance(
    ledger, event_id, account_id, amount_cents
):
    """evento inválido levanta InvalidCreditError e não mexe no saldo."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)

    assert ledger.balance("acc-1") == 0


def test_rejected_event_id_can_be_used_later(ledger):
    """evento recusado não é gravado, então o event_id continua livre."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -1000)

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert result.balance_cents == 1000
    assert ledger.balance("acc-1") == 1000

