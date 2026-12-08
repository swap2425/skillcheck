"""Reference oracle for ledger_engine."""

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
    def __init__(self) -> None:
        self._accts: dict[str, list] = {}  # id -> [currency, balance, allow_overdraft]
        self._txs: dict[str, TransferReceipt] = {}

    def create_account(self, account_id: str, currency: str, allow_overdraft: bool = False) -> None:
        if not account_id or not currency or account_id in self._accts:
            raise ValueError("invalid or duplicate account")
        self._accts[account_id] = [currency, Decimal("0"), allow_overdraft]

    def balance(self, account_id: str) -> Decimal:
        return self._accts[account_id][1]

    def transfer(self, tx_id: str, src: str, dst: str, amount: Decimal, currency: str) -> TransferReceipt:
        if not tx_id:
            raise ValueError("empty tx_id")
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise ValueError("amount must be a finite positive Decimal")
        prior = self._txs.get(tx_id)
        if prior is not None:
            if (prior.src, prior.dst, prior.amount, prior.currency) == (src, dst, amount, currency):
                return prior
            raise ValueError("conflicting tx_id")
        s, d = self._accts[src], self._accts[dst]
        if src == dst:
            raise ValueError("self-transfer")
        if s[0] != currency or d[0] != currency:
            raise ValueError("currency mismatch")
        if not s[2] and s[1] < amount:
            raise ValueError("insufficient funds")
        s[1] -= amount
        d[1] += amount
        self._txs[tx_id] = TransferReceipt(tx_id, src, dst, amount, currency)
        return self._txs[tx_id]
