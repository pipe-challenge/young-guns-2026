import threading
from ledger import CreditLedger


def test_concurrent_same_event_is_applied_only_once(ledger):
    results = []

    def worker():
        res = ledger.apply_credit("evt-concurrent-1", "acc-1", 1000)
        results.append(res)

    threads = [threading.Thread(target=worker) for _ in range(10)]

    for t in threads:
        t.start()
    for t in threads:
        t.join()

    applied_count = sum(1 for r in results if r.applied is True)

    assert applied_count == 1
    assert ledger.balance("acc-1") == 1000