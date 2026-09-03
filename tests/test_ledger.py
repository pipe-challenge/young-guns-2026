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


# Testa se aplicar o mesmo evento em várias threads ao mesmo tempo credita só uma vez
def test_concurrent_same_event_is_applied_once(database_path):
    ledger = CreditLedger(database_path)
    results = []
    results_lock = threading.Lock()
    barrier = threading.Barrier(10)

    def worker():
        barrier.wait()
        result = ledger.apply_credit("evt-race", "acc-1", 1000)
        with results_lock:
            results.append(result)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    applied_count = sum(1 for result in results if result.applied)
    assert applied_count == 1
    assert ledger.balance("acc-1") == 1000


# Testa se duas instâncias no mesmo banco também creditam só uma vez
def test_two_instances_same_database_apply_once(tmp_path):
    path = str(tmp_path / "ledger.db")

    ledger_a = CreditLedger(path)
    ledger_b = CreditLedger(path)
    results = []
    results_lock = threading.Lock()
    barrier = threading.Barrier(2)

    def worker(ledger):
        barrier.wait()
        result = ledger.apply_credit("evt-shared", "acc-1", 1000)
        with results_lock:
            results.append(result)

    threads = [
        threading.Thread(target=worker, args=(ledger_a,)),
        threading.Thread(target=worker, args=(ledger_b,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    applied_count = sum(1 for result in results if result.applied)
    assert applied_count == 1
    assert ledger_a.balance("acc-1") == 1000


# Testa se dados inválidos levantam erro e não mudam o saldo
@pytest.mark.parametrize(
    "event_id, account_id, amount_cents",
    [
        ("", "acc-1", 1000),
        ("evt-1", "", 1000),
        ("evt-1", "acc-1", 0),
        ("evt-1", "acc-1", -500),
    ],
)
def test_invalid_credit_raises_and_does_not_change_state(
    ledger, event_id, account_id, amount_cents
):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)

    assert ledger.balance("acc-1") == 0


# Testa se um event_id recusado pode ser reaproveitado num evento válido
def test_rejected_event_id_can_be_reused_with_a_valid_event(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -500)

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000


# Testa se dois eventos diferentes, em paralelo, somam certo
def test_concurrent_different_events_both_accumulate(database_path):
    ledger = CreditLedger(database_path)
    barrier = threading.Barrier(2)

    def worker(event_id, amount_cents):
        barrier.wait()
        ledger.apply_credit(event_id, "acc-1", amount_cents)

    threads = [
        threading.Thread(target=worker, args=("evt-1", 1000)),
        threading.Thread(target=worker, args=("evt-2", 250)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert ledger.balance("acc-1") == 1250