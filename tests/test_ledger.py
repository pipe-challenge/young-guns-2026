import threading

import pytest

from ledger import CreditLedger, InvalidCreditError


# Funcionamento base


def test_applies_credit_once(ledger):
    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is True
    assert result.balance_cents == 1000
    assert ledger.balance("acc-1") == 1000


def test_accounts_are_independent(ledger):
    ledger.apply_credit("evt-1", "acc-1", 1000)
    ledger.apply_credit("evt-2", "acc-2", 700)

    assert ledger.balance("acc-1") == 1000
    assert ledger.balance("acc-2") == 700


def test_unknown_account_has_zero_balance(ledger):
    assert ledger.balance("acc-inexistente") == 0


# Idempotência — mesmo event_id em sequência credita uma única vez


def test_duplicate_event_is_applied_only_once(ledger):
    ledger.apply_credit("evt-1", "acc-1", 1000)
    result = ledger.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is False
    assert ledger.balance("acc-1") == 1000


# Idempotência no restart — event_id já aplicado persiste após reinício


def test_duplicate_event_is_ignored_after_restart(database_path):
    CreditLedger(database_path).apply_credit("evt-1", "acc-1", 1000)

    restarted = CreditLedger(database_path)
    result = restarted.apply_credit("evt-1", "acc-1", 1000)

    assert result.applied is False
    assert restarted.balance("acc-1") == 1000


# Concorrência — mesmo event_id em threads simultâneas credita uma única vez


def test_concurrent_same_event_credited_once(database_path):
    ledger = CreditLedger(database_path)
    results = []
    errors = []

    def apply():
        try:
            result = ledger.apply_credit("evt-concurrent", "acc-1", 1000)
            results.append(result)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=apply)
    t2 = threading.Thread(target=apply)

    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors, f"Exceções inesperadas: {errors}"

    applied_count = sum(1 for r in results if r.applied)
    assert applied_count == 1, (
        f"Esperado 1 aplicação, obtido {applied_count}. "
        "O mesmo evento foi creditado mais de uma vez em paralelo."
    )
    assert ledger.balance("acc-1") == 1000, (
        f"Saldo esperado 1000, obtido {ledger.balance('acc-1')}. "
        "Crédito duplicado detectado."
    )


# Múltiplas instâncias — duas instâncias no mesmo banco creditam uma única vez


def test_two_instances_same_event_credited_once(database_path):
    ledger_a = CreditLedger(database_path)
    ledger_b = CreditLedger(database_path)
    results = []
    errors = []

    def apply_with(ledger):
        try:
            result = ledger.apply_credit("evt-multi-instance", "acc-1", 500)
            results.append(result)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=apply_with, args=(ledger_a,))
    t2 = threading.Thread(target=apply_with, args=(ledger_b,))

    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors, f"Exceções inesperadas: {errors}"

    applied_count = sum(1 for r in results if r.applied)
    assert applied_count == 1, (
        f"Esperado 1 aplicação, obtido {applied_count}. "
        "Duas instâncias creditaram o mesmo evento."
    )
    assert ledger_a.balance("acc-1") == 500
    assert ledger_b.balance("acc-1") == 500


# Validação de input — campos inválidos levantam InvalidCreditError


def test_empty_event_id_raises(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)

    assert ledger.balance("acc-1") == 0


def test_empty_account_id_raises(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)

    assert ledger.balance("acc-1") == 0


def test_zero_amount_raises(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)

    assert ledger.balance("acc-1") == 0


def test_negative_amount_raises(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -500)

    assert ledger.balance("acc-1") == 0


def test_rejected_event_id_can_be_reused_with_valid_data(ledger):
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-reuse", "acc-1", 0)  # inválido (amount_cents == 0)

    result = ledger.apply_credit("evt-reuse", "acc-1", 1000)  # válido

    assert result.applied is True
    assert ledger.balance("acc-1") == 1000


# Eventos diferentes somam — event_ids distintos em paralelo geram dois créditos


def test_different_events_accumulate(ledger):
    ledger.apply_credit("evt-1", "acc-1", 1000)
    ledger.apply_credit("evt-2", "acc-1", 250)

    assert ledger.balance("acc-1") == 1250


def test_concurrent_different_events_both_applied(database_path):
    ledger = CreditLedger(database_path)
    errors = []

    def apply(event_id, amount):
        try:
            ledger.apply_credit(event_id, "acc-1", amount)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=apply, args=("evt-A", 300))
    t2 = threading.Thread(target=apply, args=("evt-B", 700))

    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors, f"Exceções inesperadas: {errors}"
    assert ledger.balance("acc-1") == 1000, (
        f"Esperado 1000 (300+700), obtido {ledger.balance('acc-1')}."
    )
