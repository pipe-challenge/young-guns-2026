"""Aplica créditos em contas a partir de eventos enviados por um provedor externo.

O provedor garante que cada evento tem um `event_id` estável, mas **não** garante
entrega única: o mesmo evento pode chegar mais de uma vez, inclusive em paralelo.
"""

import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass

# event_id é PRIMARY KEY: o próprio banco recusa o mesmo evento duas vezes.
# Como a marca fica no arquivo, ela sobrevive a restart e vale para qualquer
# instância ou processo que abra o mesmo ledger.db.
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
        with closing(self._connect()) as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None desliga o controle automático de transação do
        # módulo sqlite3: quem abre e fecha transação é _transaction, explicitamente.
        return sqlite3.connect(
            self._database_path,
            timeout=DATABASE_TIMEOUT_SECONDS,
            isolation_level=None,
        )

    @contextmanager
    def _transaction(self):
        """Transação de escrita: só uma por vez, mesmo entre threads e processos.

        BEGIN IMMEDIATE pega o lock de escrita do arquivo já na abertura. Quem
        chegar junto espera na fila (até DATABASE_TIMEOUT_SECONDS) e só entra
        depois do COMMIT, já enxergando o evento que acabou de ser gravado.
        """
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def apply_credit(
        self,
        event_id: str,
        account_id: str,
        amount_cents: int,
    ) -> CreditResult:
        _validate(event_id, account_id, amount_cents)

        with self._transaction() as conn:
            if _already_applied(conn, event_id):
                return CreditResult(
                    applied=False, balance_cents=_balance(conn, account_id)
                )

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

            # Saldo lido dentro da mesma transação: é o saldo logo após este
            # crédito, sem interferência de outro evento que chegue em seguida.
            return CreditResult(applied=True, balance_cents=_balance(conn, account_id))

    def balance(self, account_id: str) -> int:
        # Leitura simples: não precisa disputar o lock de escrita.
        with closing(self._connect()) as conn:
            return _balance(conn, account_id)


def _already_applied(conn: sqlite3.Connection, event_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM applied_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    return row is not None


def _balance(conn: sqlite3.Connection, account_id: str) -> int:
    row = conn.execute(
        "SELECT balance_cents FROM accounts WHERE account_id = ?", (account_id,)
    ).fetchone()
    return row[0] if row else 0


def _validate(event_id: str, account_id: str, amount_cents: int) -> None:
    """Recusa o evento antes de tocar no banco: nada é gravado e o event_id
    continua livre para um evento válido no futuro."""
    if _is_blank(event_id):
        raise InvalidCreditError("event_id não pode ser vazio")
    if _is_blank(account_id):
        raise InvalidCreditError("account_id não pode ser vazio")
    if amount_cents <= 0:
        raise InvalidCreditError(
            f"amount_cents precisa ser maior que zero, recebido: {amount_cents}"
        )


def _is_blank(text: str) -> bool:
    return not text or not text.strip()
