from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from ledger import CreditLedger


def test_same_event_is_applied_once_across_concurrent_instances(database_path):
    ledgers = [CreditLedger(database_path), CreditLedger(database_path)]
    start_together = Barrier(len(ledgers))

    def apply_credit(ledger):
        start_together.wait(timeout=5)
        return ledger.apply_credit("evt-concurrent", "acc-1", 1000)

    with ThreadPoolExecutor(max_workers=len(ledgers)) as executor:
        results = list(executor.map(apply_credit, ledgers))

    assert sum(result.applied for result in results) == 1
    assert CreditLedger(database_path).balance("acc-1") == 1000


def test_different_events_are_accumulated_concurrently(database_path):
    ledgers = [CreditLedger(database_path), CreditLedger(database_path)]
    events = [("evt-1", 1000), ("evt-2", 250)]
    start_together = Barrier(len(ledgers))

    def apply_credit(args):
        ledger, (event_id, amount_cents) = args
        start_together.wait(timeout=5)
        return ledger.apply_credit(event_id, "acc-1", amount_cents)

    with ThreadPoolExecutor(max_workers=len(ledgers)) as executor:
        results = list(executor.map(apply_credit, zip(ledgers, events)))

    assert all(result.applied for result in results)
    assert CreditLedger(database_path).balance("acc-1") == 1250
