"""Aplica créditos em contas a partir de eventos enviados por um provedor externo.

O provedor garante que cada evento tem um `event_id` estável, mas **não** garante
entrega única: o mesmo evento pode chegar mais de uma vez, inclusive em paralelo.
"""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

# 1. MUDANÇA NO SCHEMA: Transformamos event_id em PRIMARY KEY. 
# Isso garante a idempotência a nível de banco de dados.
SCHEMA = """
CREATE TABLE IF NOT EXISTS applied_events (
    event_id     TEXT    PRIMARY KEY,
    account_id   TEXT    NOT NULL,
    amount_cents INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id    TEXT    PRIMARY KEY,
    balance_cents INTEGER NOT NULL DEFAULT 0
);
"""

DATABASE_TIMEOUT_SECONDS = 5


class InvalidCreditError(Exception):
    """Raised when the incoming credit event is not valid."""


@dataclass
class CreditResult:
    applied: bool
    balance_cents: int


class CreditLedger:
    def __init__(self, database_path: str):
        self._database_path = database_path
        # REMOVIDO: self._processed_event_ids (O controle em memória era o que falhava no restart)
        with self._transaction() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _transaction(self):
        # 2. CONCORRÊNCIA: Adicionamos isolation_level="IMMEDIATE".
        # Isso diz ao SQLite para criar uma fila de espera se múltiplas threads/processos
        # tentarem escrever ao mesmo tempo, evitando o erro "database is locked".
        conn = sqlite3.connect(
            self._database_path, 
            timeout=DATABASE_TIMEOUT_SECONDS,
            isolation_level="IMMEDIATE"
        )
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def apply_credit(
        self,
        event_id: str,
        account_id: str,
        amount_cents: int,
    ) -> CreditResult:
        
        # 3. VALIDAÇÃO DE INPUT: Garantindo as regras de negócio
        if not event_id or not account_id:
            raise InvalidCreditError("event_id e account_id não podem ser vazios.")
        if amount_cents <= 0:
            raise InvalidCreditError("amount_cents deve ser maior que zero.")

        with self._transaction() as conn:
            # 4. IDEMPOTÊNCIA: Tentamos inserir o evento. Se falhar, é duplicado.
            try:
                conn.execute(
                    "INSERT INTO applied_events (event_id, account_id, amount_cents)"
                    " VALUES (?, ?, ?)",
                    (event_id, account_id, amount_cents),
                )
            except sqlite3.IntegrityError:
                # O evento já existe (IntegrityError disparado pela PRIMARY KEY).
                # Buscamos o saldo atual na MESMA transação para devolver sem alterar nada.
                row = conn.execute(
                    "SELECT balance_cents FROM accounts WHERE account_id = ?",
                    (account_id,)
                ).fetchone()
                current_balance = row[0] if row else 0
                return CreditResult(applied=False, balance_cents=current_balance)

            # 5. ATUALIZAÇÃO ATÔMICA: Usamos UPSERT (ON CONFLICT DO UPDATE)
            # Isso garante que a soma ocorra no banco, eliminando a condição de corrida.
            cursor = conn.execute(
                """
                INSERT INTO accounts (account_id, balance_cents)
                VALUES (?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                balance_cents = balance_cents + excluded.balance_cents
                RETURNING balance_cents
                """,
                (account_id, amount_cents),
            )
            
            new_balance = cursor.fetchone()[0]
            
            return CreditResult(applied=True, balance_cents=new_balance)

    def balance(self, account_id: str) -> int:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT balance_cents FROM accounts WHERE account_id = ?",
                (account_id,),
            ).fetchone()

        return row[0] if row else 0