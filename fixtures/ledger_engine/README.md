# Ledger Engine Fixture

Implement `Ledger` in `ledger.py` using only the Python standard library (`decimal.Decimal`).

## Public Interface
- `TransferReceipt(tx_id, src, dst, amount, currency)` (frozen dataclass)
- `Ledger()`
- `create_account(account_id: str, currency: str, allow_overdraft: bool = False) -> None`
- `transfer(tx_id: str, src: str, dst: str, amount: Decimal, currency: str) -> TransferReceipt`
- `balance(account_id: str) -> Decimal`
