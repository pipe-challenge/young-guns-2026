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
        self._validate(event_id, account_id, amount_cents)

        with self._transaction() as conn:
            # the primary key of applied_events determines duplicates: 
            # OR IGNORE does not insert or raise an error on a retry, 
            # and rowcount indicates whether this process was the one that registered the event.
            cursor = conn.execute(
                "INSERT OR IGNORE INTO applied_events"
                " (event_id, account_id, amount_cents)"
                " VALUES (?, ?, ?)",
                (event_id, account_id, amount_cents),
            )
            applied = cursor.rowcount == 1

            if applied:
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

            # read within the same transaction: the returned balance reflects the state associated 
            # with this event, rather than a value from another worker.
            balance_cents = self._balance(conn, account_id)

        return CreditResult(applied=applied, balance_cents=balance_cents)

    def balance(self, account_id: str) -> int:
        with self._transaction() as conn:
            return self._balance(conn, account_id)

    @staticmethod
    def _validate(event_id: str, account_id: str, amount_cents: int) -> None:
        for field_name, value in (("event_id", event_id), ("account_id", account_id)):
            if not isinstance(value, str) or not value.strip():
                raise InvalidCreditError(
                    f"{field_name} must be a non-empty string,"
                    f" got {value!r}"
                )

        if amount_cents is None:
            raise InvalidCreditError(
                "amount_cents is required and must be a positive number of"
                " cents, got None"
            )

        if not isinstance(amount_cents, int):
            raise InvalidCreditError(
                "amount_cents must be an integer number of cents, got"
                f" {type(amount_cents).__name__} {amount_cents!r}"
            )

        if amount_cents <= 0:
            raise InvalidCreditError(
                "amount_cents must be greater than zero, got"
                f" {amount_cents}"
            )

    @staticmethod
    def _balance(conn: sqlite3.Connection, account_id: str) -> int:
        row = conn.execute(
            "SELECT balance_cents FROM accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()

        return row[0] if row else 0
