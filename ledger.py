"""Aplica créditos em contas a partir de eventos enviados por um provedor externo.

O provedor garante que cada evento tem um `event_id` estável, mas **não** garante
entrega única: o mesmo evento pode chegar mais de uma vez, inclusive em paralelo.
"""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

from exceptions import CreditOverflowError, InvalidCreditError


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
SQLITE_BUSY_TIMEOUT_MS = DATABASE_TIMEOUT_SECONDS * 1000
SQLITE_INTEGER_MAX = 2**63 - 1


@dataclass
class CreditResult:
    applied: bool
    balance_cents: int


class CreditLedger:
    def __init__(self, database_path: str):
        self._database_path = database_path
        self._init_database()

    def _init_database(self) -> None:
        conn = sqlite3.connect(
            self._database_path,
            timeout=DATABASE_TIMEOUT_SECONDS,
        )
        try:
            conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if mode.lower() != "wal":
                try:
                    conn.execute("PRAGMA journal_mode = WAL")
                except sqlite3.OperationalError:
                    pass
            conn.executescript(SCHEMA)
        finally:
            conn.close()

    @contextmanager
    def _transaction(self, *, begin_immediate: bool = False):
        conn = sqlite3.connect(
            self._database_path,
            timeout=DATABASE_TIMEOUT_SECONDS,
        )
        try:
            conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
            if begin_immediate:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _validate_credit_input(
        event_id: str,
        account_id: str,
        amount_cents: int,
    ) -> None:
        if type(event_id) is not str or not event_id.strip():
            raise InvalidCreditError("event_id must be a non-empty string")
        if type(account_id) is not str or not account_id.strip():
            raise InvalidCreditError("account_id must be a non-empty string")
        if type(amount_cents) is not int or amount_cents <= 0:
            raise InvalidCreditError("amount_cents must be a positive integer")
        if amount_cents > SQLITE_INTEGER_MAX:
            raise CreditOverflowError("amount_cents exceeds SQLite integer range")

    def apply_credit(
        self,
        event_id: str,
        account_id: str,
        amount_cents: int,
    ) -> CreditResult:
        self._validate_credit_input(event_id, account_id, amount_cents)

        with self._transaction(begin_immediate=True) as conn:
            insert_cursor = conn.execute(
                "INSERT OR IGNORE INTO applied_events "
                "(event_id, account_id, amount_cents) VALUES (?, ?, ?)",
                (event_id, account_id, amount_cents),
            )

            if insert_cursor.rowcount == 0:
                row = conn.execute(
                    "SELECT balance_cents FROM accounts WHERE account_id = ?",
                    (account_id,),
                ).fetchone()
                return CreditResult(
                    applied=False,
                    balance_cents=row[0] if row else 0,
                )

            conn.execute(
                "INSERT OR IGNORE INTO accounts (account_id, balance_cents)"
                " VALUES (?, 0)",
                (account_id,),
            )
            update_cursor = conn.execute(
                "UPDATE accounts SET balance_cents = balance_cents + ?"
                " WHERE account_id = ? AND balance_cents <= ? - ?",
                (amount_cents, account_id, SQLITE_INTEGER_MAX, amount_cents),
            )
            if update_cursor.rowcount != 1:
                raise CreditOverflowError("credit exceeds account balance range")

            row = conn.execute(
                "SELECT balance_cents FROM accounts WHERE account_id = ?",
                (account_id,),
            ).fetchone()

            return CreditResult(applied=True, balance_cents=row[0])

    def balance(self, account_id: str) -> int:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT balance_cents FROM accounts WHERE account_id = ?",
                (account_id,),
            ).fetchone()

        return row[0] if row else 0
