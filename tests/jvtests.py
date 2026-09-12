import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
import pytest

from ledger import CreditLedger, CreditResult, InvalidCreditError


# =====================================================================
# 1. VALIDAÇÃO DE INPUT (Item 5 do README)
# =====================================================================

def test_rejects_empty_event_id(ledger):
    """event_id vazio deve levantar InvalidCreditError e não alterar saldo."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("", "acc-1", 1000)
    assert ledger.balance("acc-1") == 0


def test_rejects_empty_account_id(ledger):
    """account_id vazio deve levantar InvalidCreditError."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "", 1000)


def test_rejects_zero_amount(ledger):
    """amount_cents == 0 deve levantar InvalidCreditError."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", 0)
    assert ledger.balance("acc-1") == 0


def test_rejects_negative_amount(ledger):
    """amount_cents < 0 deve levantar InvalidCreditError."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", "acc-1", -500)
    assert ledger.balance("acc-1") == 0


def test_rejected_event_id_can_be_reused_validly(ledger):
    """Um event_id recusado por validação ainda pode ser usado depois em evento válido."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-retry", "acc-1", -100)

    # Agora enviamos o mesmo event_id com valor válido
    result = ledger.apply_credit("evt-retry", "acc-1", 500)
    assert result.applied is True
    assert result.balance_cents == 500
    assert ledger.balance("acc-1") == 500


# =====================================================================
# 2. CENÁRIOS BANCÁRIOS REAIS: SANITIZAÇÃO E TIPAGEM ESTREITA
# =====================================================================

def test_rejects_whitespace_only_ids(ledger):
    """
    Em sistemas bancários, IDs contendo apenas espaços em branco ('   ')
    são nulos na prática e não devem ser aceitos.
    """
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("   ", "acc-1", 1000)

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", " \t \n ", 1000)


def test_rejects_non_integer_or_boolean_amounts(ledger):
    """
    Em ledger financeiro, centavos NUNCA podem ser float (perda de precisão IEEE-754),
    nem string ou boolean (bool é subclasse de int no Python: isinstance(True, int) == True).
    """
    # Float não deve ser aceito
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-float", "acc-1", 10.5)  # type: ignore

    # Booleano True (que equivale a 1 em int) não deve ser aceito como valor monetário
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-bool", "acc-1", True)  # type: ignore

    # String não convertida
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-str", "acc-1", "1000")  # type: ignore


def test_rejects_none_as_identifiers(ledger):
    """Identificadores nulos (None) devem ser rejeitados."""
    with pytest.raises(InvalidCreditError):
        ledger.apply_credit(None, "acc-1", 1000)  # type: ignore

    with pytest.raises(InvalidCreditError):
        ledger.apply_credit("evt-1", None, 1000)  # type: ignore


# =====================================================================
# 3. CONCORRÊNCIA EM THREADS (Item 3 do README - Obrigatório)
# =====================================================================

def test_concurrent_duplicate_events_same_instance(ledger):
    """
    Mesmo event_id enviado ao mesmo tempo em múltiplas threads na mesma instância.
    Exatamente uma deve ter applied=True e o saldo final deve ser exatamente o de 1 crédito.
    """
    num_threads = 10
    event_id = "evt-concurrent-1"
    account_id = "acc-concurrent-1"
    amount = 1000

    barrier = threading.Barrier(num_threads)
    results = []

    def worker():
        barrier.wait()  # Garante que todas as threads iniciem exatamente juntas
        res = ledger.apply_credit(event_id, account_id, amount)
        results.append(res)

    threads = [threading.Thread(target=worker) for _ in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    applied_count = sum(1 for r in results if r.applied)
    ignored_count = sum(1 for r in results if not r.applied)

    assert applied_count == 1, f"Esperado 1 aplicado, mas foram {applied_count}"
    assert ignored_count == num_threads - 1
    assert ledger.balance(account_id) == amount


# =====================================================================
# 4. MÚLTIPLAS INSTÂNCIAS NO MESMO BANCO (Item 4 do README)
# =====================================================================

def test_concurrent_duplicate_events_multiple_instances(database_path):
    """
    Duas ou mais instâncias de CreditLedger apontando para o mesmo banco,
    recebendo o mesmo evento concorrentemente.
    """
    num_instances = 5
    ledgers = [CreditLedger(database_path) for _ in range(num_instances)]
    event_id = "evt-multi-inst-1"
    account_id = "acc-multi-inst"
    amount = 2000

    barrier = threading.Barrier(num_instances)
    results = []

    def worker(inst):
        barrier.wait()
        res = inst.apply_credit(event_id, account_id, amount)
        results.append(res)

    threads = [threading.Thread(target=worker, args=(ledgers[i],)) for i in range(num_instances)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    applied_count = sum(1 for r in results if r.applied)
    assert applied_count == 1, f"Esperado 1 aplicado entre instâncias, mas foram {applied_count}"
    assert CreditLedger(database_path).balance(account_id) == amount


# =====================================================================
# 5. EVENTOS DIFERENTES SOMAM EM PARALELO (Item 6 do README)
# =====================================================================

def test_different_events_in_parallel_accumulate_correctly(ledger):
    """
    Eventos distintos executando simultaneamente na mesma conta devem somar todos
    sem lost-updates ou deadlocks.
    """
    num_events = 10
    amount_per_event = 100
    account_id = "acc-parallel-sum"

    barrier = threading.Barrier(num_events)
    results = []

    def worker(index):
        barrier.wait()
        res = ledger.apply_credit(f"evt-diff-{index}", account_id, amount_per_event)
        results.append(res)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_events)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    applied_count = sum(1 for r in results if r.applied)
    assert applied_count == num_events
    assert ledger.balance(account_id) == num_events * amount_per_event


# =====================================================================
# 6. IDEMPOTÊNCIA COM DIVERGÊNCIA E SALDO ATUALIZADO
# =====================================================================

def test_duplicate_event_with_tampered_payload_does_not_affect_balance(ledger):
    """
    Se o mesmo event_id for reenviado com valor ou conta diferentes,
    ele deve ser ignorado (applied=False) e nada deve ser alterado.
    """
    r1 = ledger.apply_credit("evt-orig", "acc-1", 1000)
    assert r1.applied is True

    # Tentativa com o mesmo event_id mas conta e valor diferentes
    r2 = ledger.apply_credit("evt-orig", "acc-2", 5000)
    assert r2.applied is False
    assert ledger.balance("acc-1") == 1000
    assert ledger.balance("acc-2") == 0


def test_duplicate_retry_returns_current_balance_of_account(ledger):
    """
    Quando um evento duplicado é ignorado (applied=False), o balance_cents
    retornado deve refletir o saldo ATUAL da conta no momento da consulta.
    """
    # 1. Aplica crédito inicial
    r1 = ledger.apply_credit("evt-base", "acc-balance-check", 1000)
    assert r1.applied is True
    assert r1.balance_cents == 1000

    # 2. Outro crédito entra na mesma conta
    r2 = ledger.apply_credit("evt-extra", "acc-balance-check", 500)
    assert r2.applied is True
    assert r2.balance_cents == 1500

    # 3. Reenvio do evento base inicial
    r3 = ledger.apply_credit("evt-base", "acc-balance-check", 1000)
    assert r3.applied is False
    # O saldo retornado deve ser o saldo atualizado da conta (1500)
    assert r3.balance_cents == 1500


# =====================================================================
# 7. AUDITORIA CONTÁBIL (Invariante do Ledger / Reconciliation)
# =====================================================================

def test_ledger_audit_trail_reconciliation(database_path):
    """
    Invariante contábil:
    A soma histórica de todos os créditos gravados em 'applied_events'
    deve ser EXATAMENTE igual ao 'balance_cents' gravado na tabela 'accounts'.
    """
    ledger = CreditLedger(database_path)
    acc = "acc-audit"

    # Sequência de operações válidas, duplicadas e inválidas
    ledger.apply_credit("evt-aud-1", acc, 1000)
    ledger.apply_credit("evt-aud-2", acc, 2500)
    ledger.apply_credit("evt-aud-1", acc, 1000)  # duplicado

    try:
        ledger.apply_credit("evt-aud-inv", acc, -500)  # inválido
    except InvalidCreditError:
        pass

    ledger.apply_credit("evt-aud-3", acc, 750)

    # Inspeciona diretamente as tabelas do banco SQLite
    conn = sqlite3.connect(database_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT SUM(amount_cents) FROM applied_events WHERE account_id = ?", (acc,))
        total_applied = cur.fetchone()[0] or 0

        cur.execute("SELECT balance_cents FROM accounts WHERE account_id = ?", (acc,))
        account_balance = cur.fetchone()[0] or 0
    finally:
        conn.close()

    assert total_applied == 4250
    assert account_balance == 4250
    assert ledger.balance(acc) == 4250


# =====================================================================
# 8. TESTE DE ESTRESSE COM TRÁFEGO MISTO (Chaos / Peak Traffic)
# =====================================================================

def test_high_concurrency_stress_traffic_mix(database_path):
    """
    Simula cenário de pico com tráfego misto concorrente:
    - Retries simultâneos de eventos idênticos
    - Eventos novos legítimos
    - Eventos com parâmetros inválidos
    Nenhum erro de 'database is locked' não tratado deve vazar e o saldo final
    deve ser rigorosamente exato.
    """
    ledger = CreditLedger(database_path)
    account_id = "acc-stress"

    # 10 eventos únicos legítimos de 100 centavos cada -> total esperado = 1000
    valid_events = [f"evt-stress-{i}" for i in range(10)]
    
    # Criamos uma lista de 40 operações contendo repetidos e inválidos
    tasks = []
    # 10 eventos legítimos
    for eid in valid_events:
        tasks.append((eid, account_id, 100))
    # 20 repetições propositais (retries agressivos)
    for eid in valid_events * 2:
        tasks.append((eid, account_id, 100))
    # 10 eventos inválidos (não devem afetar o saldo)
    for i in range(10):
        tasks.append((f"evt-inv-{i}", account_id, -50))

    barrier = threading.Barrier(len(tasks))

    def execute_task(task_args):
        eid, acc, val = task_args
        barrier.wait()
        try:
            return ledger.apply_credit(eid, acc, val)
        except InvalidCreditError:
            return None

    with ThreadPoolExecutor(max_workers=len(tasks)) as executor:
        results = list(executor.map(execute_task, tasks))

    applied_valid = [r for r in results if r and r.applied]
    
    # Apenas os 10 eventos únicos devem ter sido aplicados
    assert len(applied_valid) == 10
    assert ledger.balance(account_id) == 1000
