"""Excecoes publicas do ledger."""


class LedgerError(Exception):
    """Base para erros de dominio do ledger."""


class InvalidCreditError(LedgerError):
    """Raised when an incoming credit event is invalid."""


class CreditOverflowError(InvalidCreditError):
    """Raised when a credit cannot fit in SQLite's integer range."""
