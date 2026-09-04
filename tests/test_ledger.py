from ledger import CreditLedger, InvalidCreditError
import threading
import pytest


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


def test_concurrent_duplicate_events_apply_once(ledger):
    threads = []
    results = []

    def worker():
        res = ledger.apply_credit("evt-concorrente", "acc-1", 1000)
        results.append(res)

    # dispara 10 threads tentando aplicar o mesmo evento
    for _ in range(10):
        thread = threading.Thread(target=worker)
        threads.append(thread)
        thread.start()

    for thread in threads:
        thread.join()

    # verifica que apenas uma aplicação foi bem-sucedida
    applied_count = sum(1 for result in results if result.applied)
    
    assert applied_count == 1
    assert ledger.balance("acc-1") == 1000
   

def test_validation_rejects_invalid_inputs(ledger):
    #valores negativos ou zero
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-2", "acc-1", -10)
        
    #strings vazias
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 100)
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-3", "", 100)
        
    # saldo continua 0 após falhas
    assert ledger.balance("acc-1") == 0

    # teste de aplicação bem sucedida após falhas
    result = ledger.apply_credit("evt-1", "acc-1", 500)
    
    assert result.applied is True
    assert ledger.balance("acc-1") == 500
