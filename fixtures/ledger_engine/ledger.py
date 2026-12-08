"""Double-entry financial ledger engine with exact Decimal arithmetic."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class TransferReceipt:
    tx_id: str
    src: str
    dst: str
    amount: Decimal
    currency: str


class Ledger:
    """In-memory double-entry ledger supporting idempotent transfers."""

    def __init__(self) -> None:
        raise NotImplementedError

    def create_account(
        self,
        account_id: str,
        currency: str,
        allow_overdraft: bool = False,
    ) -> None:
        """Create an account with initial balance `Decimal("0")`.

        Raises:
            ValueError: If `account_id` already exists or `account_id`/`currency` is empty.
        """
        raise NotImplementedError

    def transfer(
        self,
        tx_id: str,
        src: str,
        dst: str,
        amount: Decimal,
        currency: str,
    ) -> TransferReceipt:
        """Transfer `amount` in `currency` from `src` to `dst` with idempotency on `tx_id`.

        - Retrying a previously committed `tx_id` with identical `(src, dst, amount, currency)`
          returns the original `TransferReceipt` without debiting/crediting again.
        - Reusing a previously committed `tx_id` with a conflicting payload raises `ValueError`.
        - Failed transfers must leave balances unchanged and must not record `tx_id`.

        Raises:
            KeyError: If `src` or `dst` does not exist.
            ValueError: For empty `tx_id`, non-Decimal or float `amount`, `amount <= 0`,
                non-finite `amount`, self-transfer, currency mismatch, insufficient funds
                when `allow_overdraft` is False, or conflicting `tx_id`.
        """
        raise NotImplementedError

    def balance(self, account_id: str) -> Decimal:
        """Return the exact `Decimal` balance for `account_id`.

        Raises:
            KeyError: If `account_id` does not exist.
        """
        raise NotImplementedError
