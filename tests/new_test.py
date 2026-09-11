import pytest
from concurrent.futures import ThreadPoolExecutor
from ledger import CreditLedger, InvalidCreditError

def test_validation_rejects_invalid_inputs(ledger):
    """Garante que entradas inválidas levantam erro e não alteram saldo."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 100)
    
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 100)
        
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-2", "acc-2", 0)
        
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-3", "acc-3", -50)
        
    # Verifica se o saldo continua intacto após os erros
    assert ledger.balance("acc-1") == 0
    assert ledger.balance("acc-2") == 0

def test_concurrent_same_event_applies_only_once(database_path):
    """
    Simula uma condição de corrida: várias threads tentando aplicar
    O MESMO evento ao mesmo tempo. Apenas uma deve conseguir.
    """
    ledger = CreditLedger(database_path)
    
    event_id = "evt-race-condition"
    account_id = "acc-race"
    amount = 500
    
    number_of_threads = 50
    results = []

    def apply_credit_task():
        # Cada thread cria sua própria instância apontando pro mesmo banco
        # para simular workers diferentes o mais próximo possível.
        thread_ledger = CreditLedger(database_path)
        return thread_ledger.apply_credit(event_id, account_id, amount)

    with ThreadPoolExecutor(max_workers=number_of_threads) as executor:
        futures = [executor.submit(apply_credit_task) for _ in range(number_of_threads)]
        for f in futures:
            results.append(f.result())

    # Apenas UMA thread deve ter retornado applied=True
    successes = [r for r in results if r.applied is True]
    assert len(successes) == 1, f"O evento duplicou! Aplicado {len(successes)} vezes."
    
    # As outras 49 threads devem ter retornado applied=False
    failures = [r for r in results if r.applied is False]
    assert len(failures) == number_of_threads - 1
    
    # O saldo final deve ser exatamente o valor de 1 única aplicação (500)
    assert ledger.balance(account_id) == amount