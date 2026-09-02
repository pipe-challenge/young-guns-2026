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


def _validate(event_id: str, account_id: str, amount_cents: int) -> None:
    """Valida antes de qualquer escrita.

    O requisito diz que um evento recusado nao pode deixar rastro: nem mexer no
    saldo, nem ocupar o event_id. Por isso a validacao roda fora da transacao,
    antes de abrir conexao com o banco.
    """
    if not event_id:
        raise InvalidCreditError("event_id nao pode ser vazio")

    if not account_id:
        raise InvalidCreditError("account_id nao pode ser vazio")

    if amount_cents <= 0:
        raise InvalidCreditError(
            f"amount_cents deve ser maior que zero, recebido {amount_cents}"
        )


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
        _validate(event_id, account_id, amount_cents)

        with self._transaction() as conn:
            # Quem decide se o evento é novo é a PRIMARY KEY de applied_events,
            # não um estado do processo: o INSERT de um event_id já aplicado é
            # ignorado e rowcount volta 0. O banco é o único recurso comum a
            # threads, processos e restarts, então a garantia mora nele.
            applied = bool(
                conn.execute(
                    "INSERT OR IGNORE INTO applied_events"
                    " (event_id, account_id, amount_cents) VALUES (?, ?, ?)",
                    (event_id, account_id, amount_cents),
                ).rowcount
            )

            if applied:
                conn.execute(
                    "INSERT INTO accounts (account_id, balance_cents) VALUES (?, ?)"
                    " ON CONFLICT(account_id) DO UPDATE SET"
                    " balance_cents = balance_cents + excluded.balance_cents",
                    (account_id, amount_cents),
                )

            balance_cents = self._read_balance(conn, account_id)

        return CreditResult(applied=applied, balance_cents=balance_cents)

    def balance(self, account_id: str) -> int:
        with self._transaction() as conn:
            return self._read_balance(conn, account_id)

    @staticmethod
    def _read_balance(conn: sqlite3.Connection, account_id: str) -> int:
        row = conn.execute(
            "SELECT balance_cents FROM accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()

        return row[0] if row else 0
