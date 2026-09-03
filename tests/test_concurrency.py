import threading
from concurrent.futures import ThreadPoolExecutor
from ledger import CreditLedger


def test_concurrent_duplicate_events_on_same_instance(ledger):
    """Testa múltiplas threads chamando a MESMA instância com o MESMO event_id."""
    num_threads = 10
    event_id = "evt-concurrent-same-instance"
    account_id = "acc-concurrency-1"
    amount = 1000

    def worker():
        return ledger.apply_credit(event_id, account_id, amount)

    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        results = list(executor.map(lambda _: worker(), range(num_threads)))

    applied_results = [r for r in results if r.applied]

    # Apenas um evento deve ser aplicado
    assert len(applied_results) == 1
    # O saldo deve ser exatamente 1000 centavos
    assert ledger.balance(account_id) == 1000


def test_concurrent_duplicate_events_across_multiple_instances(database_path):
    """Testa múltiplos workers/instâncias no mesmo banco SQLite com o MESMO event_id."""
    num_threads = 10
    event_id = "evt-concurrent-multi-instance"
    account_id = "acc-concurrency-2"
    amount = 1000

    def worker():
        worker_ledger = CreditLedger(database_path)
        return worker_ledger.apply_credit(event_id, account_id, amount)

    with ThreadPoolExecutor(max_workers=num_threads) as executor:
        results = list(executor.map(lambda _: worker(), range(num_threads)))

    applied_results = [r for r in results if r.applied]

    # Apenas um evento deve ser aplicado entre todas as instâncias
    assert len(applied_results) == 1
    # O saldo deve ser exatamente 1000 centavos
    assert CreditLedger(database_path).balance(account_id) == 1000

