import pytest
import threading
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

def test_same_event_from_multiple_threads_credits_once(ledger):
    threads = 5
    barrier = threading.Barrier(threads)
    responses = []

    def try_aplly():
        barrier.wait()
        results = ledger.apply_credit("evt-duplicate","acc-1", 1000)
        responses.append(results)

    thread_list = [threading.Thread(target=try_aplly) for _ in range(threads)]

    for i in thread_list:
        i.start()

    for i in thread_list:
        i.join()

    successes = [r for r in responses if r.applied is True]

    assert len(successes) == 1
    assert ledger.balance("acc-1") == 1000 

@pytest.mark.parametrize(
    "event_id, account_id, amount_cents",
    [  
        ("", "acc-1", 1000),
        ("evt-1", "", 1000),
        ("evt-1", "acc-1", 0),
        ("evt-1", "acc-1", -100),
        (None,"acc-1" , 1000),
    ],
)
def test_invalid_credit_is_rejected(ledger, event_id, account_id, amount_cents):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(event_id, account_id, amount_cents)
    assert ledger.balance("acc-1") == 0

def test_event_id_free_after_rejection(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -100)

    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000

def test_duplicate_event_with_different_account_is_still_rejected(ledger):
    first_event = ledger.apply_credit("evt-1", "acc-1", 1000)
    secont_event = ledger.apply_credit("evt-1", "acc-2", 500)

    assert first_event.applied is True
    assert secont_event.applied is False
    assert ledger.balance("acc-1") == 1000
    assert ledger.balance("acc-2") == 0