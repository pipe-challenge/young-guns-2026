"""Aplica créditos em contas a partir de eventos enviados por um provedor externo.

O provedor garante que cada evento tem um `event_id` estável, mas **não** garante
entrega única: o mesmo evento pode chegar mais de uma vez, inclusive em paralelo.
"""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

# event_id como primary key para tratar duplicidade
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
        #self._processed_event_ids: set[str] = set()
        with self._transaction() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _transaction(self):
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
        # if event_id in self._processed_event_ids:
        #     return CreditResult(applied=False, balance_cents=self.balance(account_id))

        # validação de input
        if not event_id or not account_id:
            raise InvalidCreditError("event_id e account_id não podem ser vazios.")
        if amount_cents <= 0:
            raise InvalidCreditError("amount_cents deve ser maior que zero.")
    
        try:
            with self._transaction() as conn:
                conn.execute(
                    "INSERT INTO applied_events (event_id, account_id, amount_cents)"
                    " VALUES (?, ?, ?)",
                    (event_id, account_id, amount_cents),
                )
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
        
        except sqlite3.IntegrityError:
            return CreditResult(applied=False, balance_cents=self.balance(account_id))

        return CreditResult(applied=True, balance_cents=self.balance(account_id))

    def balance(self, account_id: str) -> int:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT balance_cents FROM accounts WHERE account_id = ?",
                (account_id,),
            ).fetchone()

        return row[0] if row else 0
