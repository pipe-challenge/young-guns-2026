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

def test_same_event_from_concurrent_instances_is_applied_once(database_path):
    first_worker = CreditLedger(database_path)
    second_worker = CreditLedger(database_path)
    start_together = threading.Barrier(2)
    results = []
    errors = []

    def apply_in_worker(worker):
        try:
            start_together.wait()
            results.append(
                worker.apply_credit("evt-concurrent", "acc-1", 1000)
            )
        except BaseException as error:
            errors.append(error)

    threads = [
        threading.Thread(target=apply_in_worker, args=(first_worker,)),
        threading.Thread(target=apply_in_worker, args=(second_worker,)),
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert errors == []
    assert [result.applied for result in results].count(True) == 1
    assert [result.applied for result in results].count(False) == 1
    assert first_worker.balance("acc-1") == 1000

@pytest.mark.parametrize(
    ("event_id", "account_id", "amount_cents"),
    [
        ("", "acc-1", 1000),
        ("evt-invalid", "", 1000),
        ("evt-invalid", "acc-1", 0),
    ],
)
def test_invalid_credit_does_not_change_the_ledger(
    ledger,
    event_id,
    account_id,
    amount_cents,
):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)

    assert ledger.balance("acc-1") == 0