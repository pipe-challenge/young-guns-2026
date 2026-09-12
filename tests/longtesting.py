"""Script de teste de longa duracao (Soak & Chaos Testing) para o CreditLedger.

Executa testes continuos e aleatorios cobrindo todos os cenarios do README.md:
- Eventos validos em contas multiplas
- Deduplicacao idempotente (retries identicos e com payload adulterado)
- Cenarios de falha e rejeicao de inputs invalidos (strings vazias, None, 0, negativos, float, bool, overflow)
- Reuso valido de event_id previamente rejeitado
- Concorrencia pesada com rajadas (Barrier) de mesmo evento e eventos distintos
- Simulacao de restarts e multiplas instancias conectadas ao mesmo banco
- Auditoria continua de reconciliacao contabil (SUM(applied_events) == accounts.balance)

Uso:
    python tests/longtesting.py               # Roda por 5 minutos (padrao)
    python tests/longtesting.py --duration 10 # Roda por 10 segundos (teste rapido)
"""

import argparse
import random
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

# Garante importacao do ledger a partir do workspace
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exceptions import InvalidCreditError
from ledger import CreditLedger, CreditResult, SQLITE_INTEGER_MAX


@dataclass
class ChaosStats:
    start_time: float = field(default_factory=time.time)
    total_operations: int = 0
    valid_applied: int = 0
    duplicate_identical_ignored: int = 0
    duplicate_tampered_ignored: int = 0
    invalid_inputs_rejected: int = 0
    reused_rejected_ids_applied: int = 0
    concurrent_bursts: int = 0
    parallel_accumulations: int = 0
    restarts_simulated: int = 0
    audits_passed: int = 0
    audit_failures: int = 0
    unexpected_errors: int = 0
    error_messages: List[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def record_error(self, message: str) -> None:
        with self.lock:
            self.unexpected_errors += 1
            if len(self.error_messages) < 25:
                self.error_messages.append(message)
            print(f"\n[ERROR RECORDED]: {message}")


class ChaosHarness:
    def __init__(self, database_path: str, duration_seconds: int, num_workers: int, account_pool_size: int = 6):
        self.database_path = database_path
        self.duration_seconds = duration_seconds
        self.num_workers = num_workers
        self.account_pool = [f"acc-{i}" for i in range(1, account_pool_size + 1)]
        self.stats = ChaosStats()
        self.shared_ledger = CreditLedger(self.database_path)

        # Rastreamento compartilhado seguro
        self.state_lock = threading.Lock()
        # event_id -> (account_id, amount_cents)
        self.applied_events: Dict[str, Tuple[str, int]] = {}
        # event_ids rejeitados na validacao que podem ser reutilizados validamente
        self.rejected_event_ids: List[str] = []

    def log_progress(self, elapsed: float) -> None:
        percent = min(100.0, (elapsed / self.duration_seconds) * 100)
        ops_per_sec = self.stats.total_operations / max(1.0, elapsed)
        remaining = max(0, int(self.duration_seconds - elapsed))
        rem_m, rem_s = divmod(remaining, 60)
        el_m, el_s = divmod(int(elapsed), 60)

        sys.stdout.write(
            f"\r\033[K[{el_m:02d}:{el_s:02d} / {rem_m:02d}:{rem_s:02d} ({percent:4.1f}%)] "
            f"Ops: {self.stats.total_operations:,} ({ops_per_sec:5.1f} op/s) | "
            f"Aplicados: {self.stats.valid_applied:,} | "
            f"Dups: {self.stats.duplicate_identical_ignored + self.stats.duplicate_tampered_ignored:,} | "
            f"Invalidos: {self.stats.invalid_inputs_rejected:,} | "
            f"Auditorias: {self.stats.audits_passed} OK | "
            f"Falhas: {self.stats.unexpected_errors + self.stats.audit_failures}"
        )
        sys.stdout.flush()

    # =========================================================================
    # CENARIOS DE TESTE
    # =========================================================================

    def scenario_valid_new(self) -> None:
        """Aplica um evento inedito e valido."""
        event_id = f"evt-new-{uuid.uuid4().hex[:10]}"
        account_id = random.choice(self.account_pool)
        amount_cents = random.randint(10, 5000)

        try:
            res = self.shared_ledger.apply_credit(event_id, account_id, amount_cents)
            if not res.applied:
                self.stats.record_error(f"Evento novo {event_id} retornou applied=False")
                return

            with self.state_lock:
                self.applied_events[event_id] = (account_id, amount_cents)

            with self.stats.lock:
                self.stats.valid_applied += 1
                self.stats.total_operations += 1
        except Exception as e:
            self.stats.record_error(f"Erro em scenario_valid_new: {type(e).__name__}: {e}")

    def scenario_duplicate_identical(self) -> None:
        """Reenvia um evento ja aplicado com o mesmo payload."""
        with self.state_lock:
            if not self.applied_events:
                return
            event_id, (account_id, amount_cents) = random.choice(list(self.applied_events.items()))

        try:
            res = self.shared_ledger.apply_credit(event_id, account_id, amount_cents)
            if res.applied:
                self.stats.record_error(f"Duplicata identica de {event_id} retornou applied=True!")
                return

            # O saldo retornado no momento do retry nao pode ser negativo
            if res.balance_cents < 0:
                self.stats.record_error(f"Duplicata {event_id} retornou saldo negativo: {res.balance_cents}")
                return

            # Sob concorrencia, outras threads podem ter creditado a conta entre a resposta e a consulta;
            # o saldo da conta so pode aumentar ou permanecer igual (monotonamente crescente).
            current_bal = self.shared_ledger.balance(account_id)
            if res.balance_cents > current_bal:
                self.stats.record_error(
                    f"Duplicata {event_id} retornou balance_cents={res.balance_cents} > atual {current_bal}"
                )

            with self.stats.lock:
                self.stats.duplicate_identical_ignored += 1
                self.stats.total_operations += 1
        except Exception as e:
            self.stats.record_error(f"Erro em scenario_duplicate_identical: {type(e).__name__}: {e}")

    def scenario_duplicate_tampered(self) -> None:
        """Reenvia um evento ja aplicado, mas com conta ou valor adulterado."""
        with self.state_lock:
            if not self.applied_events:
                return
            event_id, (orig_account, orig_amount) = random.choice(list(self.applied_events.items()))

        # Usa uma conta destino exclusiva para garantir que nenhum credito fantasma e criado nela
        tampered_account = f"acc-tampered-{uuid.uuid4().hex[:8]}"
        tampered_amount = orig_amount + random.randint(100, 500)

        try:
            res = self.shared_ledger.apply_credit(event_id, tampered_account, tampered_amount)

            if res.applied:
                self.stats.record_error(f"Evento adulterado {event_id} foi aceito (applied=True)!")
                return

            # A conta adulterada nunca deve existir nem receber saldo (deve ser rigorosamente 0)
            tampered_bal = self.shared_ledger.balance(tampered_account)
            if tampered_bal != 0 or res.balance_cents != 0:
                self.stats.record_error(
                    f"Conta adulterada {tampered_account} recebeu credito indevido: bal={tampered_bal}, res={res.balance_cents}"
                )

            with self.stats.lock:
                self.stats.duplicate_tampered_ignored += 1
                self.stats.total_operations += 1
        except Exception as e:
            self.stats.record_error(f"Erro em scenario_duplicate_tampered: {type(e).__name__}: {e}")

    def scenario_invalid_inputs(self) -> None:
        """Submete uma variedade de entradas invalidas e checa que todas levantam InvalidCreditError."""
        event_id_candidate = f"evt-inv-{uuid.uuid4().hex[:8]}"
        account_id = random.choice(self.account_pool)

        # Gerador aleatorio de payloads invalidos
        invalid_cases = [
            ("", account_id, 1000, "event_id vazio"),
            ("   ", account_id, 1000, "event_id somente espacos"),
            (" \t\n ", account_id, 1000, "event_id whitespace complexo"),
            (None, account_id, 1000, "event_id None"),
            (12345, account_id, 1000, "event_id int"),
            (False, account_id, 1000, "event_id booleano"),
            (event_id_candidate, "", 1000, "account_id vazio"),
            (event_id_candidate, "   ", 1000, "account_id espacos"),
            (event_id_candidate, None, 1000, "account_id None"),
            (event_id_candidate, 9999, 1000, "account_id int"),
            (event_id_candidate, account_id, 0, "amount_cents zero"),
            (event_id_candidate, account_id, -random.randint(1, 5000), "amount_cents negativo"),
            (event_id_candidate, account_id, 10.5, "amount_cents float"),
            (event_id_candidate, account_id, True, "amount_cents True"),
            (event_id_candidate, account_id, False, "amount_cents False"),
            (event_id_candidate, account_id, "1000", "amount_cents string"),
            (event_id_candidate, account_id, None, "amount_cents None"),
            (event_id_candidate, account_id, SQLITE_INTEGER_MAX + 10, "amount_cents overflow"),
        ]

        eid, acc, val, case_name = random.choice(invalid_cases)

        try:
            self.shared_ledger.apply_credit(eid, acc, val)  # type: ignore
            self.stats.record_error(f"Entrada invalida aceita sem erro! Caso: {case_name}")
        except InvalidCreditError:
            # Comportamento esperado!
            with self.stats.lock:
                self.stats.invalid_inputs_rejected += 1
                self.stats.total_operations += 1

            # Se o event_id era uma string nao vazia e valida, registramos para testar reuso
            if isinstance(eid, str) and eid.strip():
                with self.state_lock:
                    if len(self.rejected_event_ids) < 500:
                        self.rejected_event_ids.append(eid)
        except Exception as e:
            self.stats.record_error(f"Excecao inesperada para caso {case_name}: {type(e).__name__}: {e}")

    def scenario_retry_after_rejected(self) -> None:
        """Garante que event_id recusado na validacao pode ser reutilizado com dados validos."""
        with self.state_lock:
            if not self.rejected_event_ids:
                return
            event_id = self.rejected_event_ids.pop()

        account_id = random.choice(self.account_pool)
        amount_cents = random.randint(50, 1500)

        try:
            res = self.shared_ledger.apply_credit(event_id, account_id, amount_cents)
            if not res.applied:
                self.stats.record_error(
                    f"event_id rejeitado anteriormente ({event_id}) nao pode ser reaproveitado validamente!"
                )
                return

            with self.state_lock:
                self.applied_events[event_id] = (account_id, amount_cents)

            with self.stats.lock:
                self.stats.reused_rejected_ids_applied += 1
                self.stats.total_operations += 1
        except Exception as e:
            self.stats.record_error(f"Erro em scenario_retry_after_rejected: {type(e).__name__}: {e}")

    def scenario_concurrent_burst(self) -> None:
        """Rajada concorrente: N threads disparam o MESMO event_id exatamente ao mesmo tempo."""
        burst_size = random.randint(4, 10)
        event_id = f"evt-burst-{uuid.uuid4().hex[:8]}"
        account_id = random.choice(self.account_pool)
        amount_cents = random.randint(100, 2000)

        barrier = threading.Barrier(burst_size)
        results: List[CreditResult] = []
        burst_errors: List[str] = []

        def worker(instance: CreditLedger):
            try:
                barrier.wait(timeout=5)
                res = instance.apply_credit(event_id, account_id, amount_cents)
                results.append(res)
            except Exception as e:
                burst_errors.append(f"{type(e).__name__}: {e}")

        # Mistura threads usando a mesma instancia e instancias separadas
        threads = [
            threading.Thread(
                target=worker,
                args=(self.shared_ledger if i % 2 == 0 else CreditLedger(self.database_path),),
            )
            for i in range(burst_size)
        ]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        if burst_errors:
            self.stats.record_error(f"Erros na rajada concorrente: {burst_errors[:3]}")

        applied_count = sum(1 for r in results if r.applied)
        if applied_count != 1:
            self.stats.record_error(
                f"Concorrencia violada em {event_id}: esperado 1 aplicado, obtido {applied_count} de {len(results)}"
            )
        else:
            with self.state_lock:
                self.applied_events[event_id] = (account_id, amount_cents)

        with self.stats.lock:
            self.stats.concurrent_bursts += 1
            self.stats.total_operations += len(results)

    def scenario_parallel_accumulate(self) -> None:
        """Rajada concorrente de eventos DISTINTOS para a MESMA conta (devem somar todos)."""
        count = random.randint(3, 6)
        account_id = random.choice(self.account_pool)
        amount_per_event = 50
        event_ids = [f"evt-diff-{uuid.uuid4().hex[:8]}" for _ in range(count)]

        barrier = threading.Barrier(count)
        results: List[CreditResult] = []

        def worker(eid: str):
            try:
                barrier.wait(timeout=5)
                res = self.shared_ledger.apply_credit(eid, account_id, amount_per_event)
                results.append(res)
            except Exception as e:
                self.stats.record_error(f"Erro em parallel_accumulate worker: {e}")

        threads = [threading.Thread(target=worker, args=(eid,)) for eid in event_ids]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        applied_count = sum(1 for r in results if r.applied)
        if applied_count != count:
            self.stats.record_error(f"Lost updates detectado: {applied_count}/{count} eventos aplicados.")
        else:
            with self.state_lock:
                for eid in event_ids:
                    self.applied_events[eid] = (account_id, amount_per_event)

        with self.stats.lock:
            self.stats.parallel_accumulations += 1
            self.stats.total_operations += len(results)

    def scenario_restart_simulation(self) -> None:
        """Simula reinicializacao de processo recriando a instancia de CreditLedger."""
        try:
            new_ledger = CreditLedger(self.database_path)
            self.shared_ledger = new_ledger

            # Valida que uma duplicata historica ainda e rejeitada
            with self.state_lock:
                if self.applied_events:
                    eid, (acc, amt) = random.choice(list(self.applied_events.items()))
                    res = new_ledger.apply_credit(eid, acc, amt)
                    if res.applied:
                        self.stats.record_error(f"Evento {eid} aplicado novamente apos restart!")

            with self.stats.lock:
                self.stats.restarts_simulated += 1
                self.stats.total_operations += 1
        except Exception as e:
            self.stats.record_error(f"Erro em scenario_restart_simulation: {type(e).__name__}: {e}")

    # =========================================================================
    # AUDITORIA DE RECONCILIACAO CONTABIL
    # =========================================================================

    def run_reconciliation_audit(self, is_final: bool = False) -> bool:
        """Verifica a integridade contabil direta nas tabelas SQLite:
        1. SUM(applied_events.amount_cents) == accounts.balance_cents para cada conta
        2. COUNT(applied_events) == total unico de eventos aplicados (na reconciliacao final)
        3. Ausencia de contas vazias, saldos anomalos ou valores invalidos
        """
        try:
            conn = sqlite3.connect(self.database_path, timeout=10.0)
            conn.execute("PRAGMA busy_timeout = 10000")
            cursor = conn.cursor()

            # 1. Total aplicado por conta vs saldo gravado (invariante contabil atomica fundamental)
            cursor.execute(
                """
                SELECT a.account_id, a.balance_cents, COALESCE(e.total_applied, 0)
                FROM accounts a
                LEFT JOIN (
                    SELECT account_id, SUM(amount_cents) AS total_applied
                    FROM applied_events
                    GROUP BY account_id
                ) e ON a.account_id = e.account_id
                """
            )
            rows = cursor.fetchall()

            for acc, bal, total_applied in rows:
                if bal != total_applied:
                    self.stats.record_error(
                        f"Reconciliacao FALHOU para conta {acc}: saldo={bal} != soma_historica={total_applied}"
                    )
                    with self.stats.lock:
                        self.stats.audit_failures += 1
                    conn.close()
                    return False

                # Na auditoria final (sem threads ativas), compara tambem com ledger.balance
                if is_final:
                    ledger_bal = self.shared_ledger.balance(acc)
                    if ledger_bal != bal:
                        self.stats.record_error(
                            f"Inconsistencia final de leitura para {acc}: balance()={ledger_bal} != SQL={bal}"
                        )
                        with self.stats.lock:
                            self.stats.audit_failures += 1
                        conn.close()
                        return False

            # 2. Na reconciliacao final (threads paradas), contagem no banco vs eventos rastreados
            if is_final:
                cursor.execute("SELECT COUNT(*) FROM applied_events")
                db_event_count = cursor.fetchone()[0]

                with self.state_lock:
                    tracked_count = len(self.applied_events)

                if db_event_count != tracked_count:
                    self.stats.record_error(
                        f"Discrepancia contabil no total de eventos: DB tem {db_event_count}, rastreados {tracked_count}"
                    )
                    with self.stats.lock:
                        self.stats.audit_failures += 1
                    conn.close()
                    return False

            # 3. Nenhuma conta vazia ou invalida
            cursor.execute("SELECT COUNT(*) FROM accounts WHERE account_id IS NULL OR TRIM(account_id) = ''")
            if cursor.fetchone()[0] > 0:
                self.stats.record_error("Conta fantasma (vazia/whitespace) encontrada na tabela accounts!")
                conn.close()
                return False

            # 4. Nenhum valor invalido gravado em applied_events
            cursor.execute(
                "SELECT COUNT(*) FROM applied_events WHERE amount_cents <= 0 OR event_id IS NULL OR TRIM(event_id) = ''"
            )
            if cursor.fetchone()[0] > 0:
                self.stats.record_error("Evento invalido persistido em applied_events!")
                conn.close()
                return False

            conn.close()
            with self.stats.lock:
                self.stats.audits_passed += 1
            return True
        except Exception as e:
            self.stats.record_error(f"Excecao na auditoria contabil: {type(e).__name__}: {e}")
            with self.stats.lock:
                self.stats.audit_failures += 1
            return False

    # =========================================================================
    # LOOP PRINCIPAL
    # =========================================================================

    def worker_loop(self, stop_event: threading.Event) -> None:
        """Loop de trabalho de cada thread disparando cenarios com pesos variados."""
        scenarios = [
            (self.scenario_valid_new, 25),
            (self.scenario_duplicate_identical, 20),
            (self.scenario_duplicate_tampered, 15),
            (self.scenario_invalid_inputs, 20),
            (self.scenario_retry_after_rejected, 8),
            (self.scenario_concurrent_burst, 6),
            (self.scenario_parallel_accumulate, 4),
            (self.scenario_restart_simulation, 2),
        ]
        funcs, weights = zip(*scenarios)

        while not stop_event.is_set():
            fn = random.choices(funcs, weights=weights)[0]
            try:
                fn()
            except Exception as e:
                self.stats.record_error(f"Erro nao capturado no worker: {type(e).__name__}: {e}")

            # Micro-pausa para dar chance de interleaving natural entre threads
            time.sleep(random.uniform(0.001, 0.015))

    def run(self) -> bool:
        print("=" * 80)
        print(" INICIANDO SOAK & CHAOS TEST - CREDIT LEDGER")
        print(f" Duracao planejada: {self.duration_seconds} segundos ({self.duration_seconds / 60:.1f} minutos)")
        print(f" Workers: {self.num_workers} threads simultaneas")
        print(f" Arquivo do Banco: {self.database_path}")
        print("=" * 80)

        stop_event = threading.Event()
        threads = [
            threading.Thread(target=self.worker_loop, args=(stop_event,), name=f"ChaosWorker-{i+1}")
            for i in range(self.num_workers)
        ]

        for t in threads:
            t.daemon = True
            t.start()

        start_time = time.time()
        next_audit_time = start_time + 3.0

        try:
            while True:
                now = time.time()
                elapsed = now - start_time
                if elapsed >= self.duration_seconds:
                    break

                self.log_progress(elapsed)

                # Executa auditoria contabil periodica
                if now >= next_audit_time:
                    self.run_reconciliation_audit()
                    next_audit_time = now + 4.0

                time.sleep(0.3)
        except KeyboardInterrupt:
            print("\n[!] Interrompido pelo usuario. Finalizando graciosamente...")
        finally:
            stop_event.set()
            for t in threads:
                t.join(timeout=2.0)

        total_elapsed = time.time() - start_time
        print(f"\n\n[OK] Teste finalizado apos {total_elapsed:.1f} segundos. Executando reconciliacao final...")

        final_audit_ok = self.run_reconciliation_audit(is_final=True)

        print("\n" + "=" * 80)
        print(" RELATORIO FINAL DE EXECUCAO")
        print("=" * 80)
        print(f" Tempo total de execucao:              {total_elapsed:.2f} s")
        print(f" Total de operacoes executadas:        {self.stats.total_operations:,}")
        print(f" Taxa media de throughput:             {self.stats.total_operations / max(1.0, total_elapsed):.1f} ops/s")
        print("-" * 80)
        print(f" 1. Eventos validos aplicados:         {self.stats.valid_applied:,}")
        print(f" 2. Duplicatas identicas ignoradas:    {self.stats.duplicate_identical_ignored:,}")
        print(f" 3. Duplicatas adulteradas ignoradas:  {self.stats.duplicate_tampered_ignored:,}")
        print(f" 4. Entradas invalidas rejeitadas:     {self.stats.invalid_inputs_rejected:,}")
        print(f" 5. Eventos recusados reaproveitados:  {self.stats.reused_rejected_ids_applied:,}")
        print(f" 6. Rajadas de concorrencia (Burst):   {self.stats.concurrent_bursts:,}")
        print(f" 7. Acumulacoes paralelas (Diff sum):  {self.stats.parallel_accumulations:,}")
        print(f" 8. Restarts simulados de processo:    {self.stats.restarts_simulated:,}")
        print(f" 9. Auditorias de reconciliacao OK:    {self.stats.audits_passed:,}")
        print("-" * 80)
        print(f" Falhas de reconciliacao:              {self.stats.audit_failures}")
        print(f" Erros inesperados / Invariantes:      {self.stats.unexpected_errors}")
        print("=" * 80)

        if self.stats.error_messages:
            print("\n[!] DETALHE DOS ERROS REGISTRADOS:")
            for idx, err in enumerate(self.stats.error_messages, 1):
                print(f"  {idx}. {err}")
            print("=" * 80)

        success = (
            self.stats.unexpected_errors == 0
            and self.stats.audit_failures == 0
            and final_audit_ok
            and self.stats.total_operations > 0
        )

        if success:
            print("\n>>> RESULTADO: SUCESSO TOTAL! TODAS AS INVARIANTES FORAM MANTIDAS. <<<\n")
        else:
            print("\n>>> RESULTADO: FALHA! INVARIANTES OU REQUISITOS FORAM VIOLADOS. <<<\n")

        return success


def main() -> int:
    parser = argparse.ArgumentParser(description="Chaos & Soak Testing para CreditLedger")
    parser.add_argument(
        "--duration",
        type=int,
        default=300,
        help="Duracao total do teste em segundos (padrao: 300 segundos = 5 minutos)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=8,
        help="Numero de threads simultaneas de ataque (padrao: 8)",
    )
    parser.add_argument(
        "--db",
        type=str,
        default="",
        help="Caminho do banco SQLite (padrao: arquivo temporario isolado)",
    )

    args = parser.parse_args()

    temp_file = None
    if not args.db:
        temp_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        db_path = temp_file.name
        temp_file.close()
        try:
            Path(db_path).unlink(missing_ok=True)
        except Exception:
            pass
    else:
        db_path = args.db

    harness = ChaosHarness(
        database_path=db_path,
        duration_seconds=args.duration,
        num_workers=args.workers,
    )

    try:
        success = harness.run()
        return 0 if success else 1
    finally:
        if temp_file is not None:
            for extra in ("", "-wal", "-shm"):
                p = Path(f"{db_path}{extra}")
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass


if __name__ == "__main__":
    sys.exit(main())
