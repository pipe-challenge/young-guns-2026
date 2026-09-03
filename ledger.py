"""Aplica créditos em contas a partir de eventos enviados por um provedor externo.

O provedor garante que cada evento tem um `event_id` estável, mas **não** garante
entrega única: o mesmo evento pode chegar mais de uma vez, inclusive em paralelo.
"""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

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
        with self._transaction() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _transaction(self):
        # timeout=DATABASE_TIMEOUT_SECONDS faz o SQLite esperar (em vez de
        # falhar na hora) quando outra conexão/processo está com o arquivo
        # travado escrevendo. É isso que permite que duas instâncias de
        # CreditLedger apontando pro mesmo arquivo se serializem sozinhas.
        conn = sqlite3.connect(self._database_path, timeout=DATABASE_TIMEOUT_SECONDS)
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
        if not event_id or not account_id or amount_cents <= 0:
            raise InvalidCreditError(
                "event_id e account_id sao obrigatorios e amount_cents deve ser positivo"
            )

        with self._transaction() as conn:
            try:
                # A PRIMARY KEY em event_id é quem garante a unicidade de verdade:
                # o SQLite serializa escritas no arquivo, então mesmo duas threads
                # ou dois processos (duas instâncias de CreditLedger no mesmo
                # ledger.db) tentando inserir o mesmo event_id ao mesmo tempo só
                # deixam um deles passar. O outro recebe IntegrityError aqui.
                conn.execute(
                    "INSERT INTO applied_events (event_id, account_id, amount_cents)"
                    " VALUES (?, ?, ?)",
                    (event_id, account_id, amount_cents),
                )
            except sqlite3.IntegrityError:
                # Já foi processado por esta ou por outra instância/thread.
                row = conn.execute(
                    "SELECT balance_cents FROM accounts WHERE account_id = ?",
                    (account_id,),
                ).fetchone()
                return CreditResult(applied=False, balance_cents=row[0] if row else 0)

            conn.execute(
                "INSERT OR IGNORE INTO accounts (account_id, balance_cents)"
                " VALUES (?, 0)",
                (account_id,),
            )
            conn.execute(
                "UPDATE accounts SET balance_cents = balance_cents + ?"
                " WHERE account_id = ?",
                (amount_cents, account_id),
            )
            balance = conn.execute(
                "SELECT balance_cents FROM accounts WHERE account_id = ?",
                (account_id,),
            ).fetchone()[0]

        return CreditResult(applied=True, balance_cents=balance)

    def balance(self, account_id: str) -> int:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT balance_cents FROM accounts WHERE account_id = ?",
                (account_id,),
            ).fetchone()

        return row[0] if row else 0