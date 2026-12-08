"""Hidden evaluation tests for the ledger_engine fixture."""

from __future__ import annotations

import importlib.util
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest


def _load_module_under_test(name: str):
    """Load `{name}.py` by file path: next to this test, else $SKILLCHECK_FIXTURE_DIR."""
    here = Path(__file__).resolve().parent
    path = here / f"{name}.py"
    if not path.is_file() and os.environ.get("SKILLCHECK_FIXTURE_DIR"):
        path = Path(os.environ["SKILLCHECK_FIXTURE_DIR"]).resolve() / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses need the module registered
    spec.loader.exec_module(mod)
    return mod


_mod = _load_module_under_test("ledger")
Ledger, TransferReceipt = _mod.Ledger, _mod.TransferReceipt


def _funded_ledger() -> Ledger:
    led = Ledger()
    led.create_account("treasury", "USD", allow_overdraft=True)
    led.create_account("alice", "USD")
    led.create_account("bob", "USD")
    led.transfer("fund-alice", "treasury", "alice", Decimal("100.00"), "USD")
    return led


def test_basic_transfer_and_balances() -> None:
    led = _funded_ledger()
    receipt = led.transfer("tx-1", "alice", "bob", Decimal("35.50"), "USD")
    assert isinstance(receipt, TransferReceipt)
    assert receipt.tx_id == "tx-1"
    assert receipt.src == "alice"
    assert receipt.dst == "bob"
    assert receipt.amount == Decimal("35.50")
    assert receipt.currency == "USD"
    assert led.balance("alice") == Decimal("64.50")
    assert led.balance("bob") == Decimal("35.50")
    assert led.balance("treasury") == Decimal("-100.00")


def test_decimal_exact_precision_no_float_drift() -> None:
    led = Ledger()
    led.create_account("treasury", "USD", allow_overdraft=True)
    led.create_account("acct", "USD")
    led.transfer("t1", "treasury", "acct", Decimal("0.10"), "USD")
    led.transfer("t2", "treasury", "acct", Decimal("0.20"), "USD")
    assert led.balance("acct") == Decimal("0.30")
    # Large value where float64 loses precision
    big = Decimal("10000000000000000.01")
    led.transfer("t3", "treasury", "acct", big, "USD")
    assert led.balance("acct") == Decimal("10000000000000000.31")


def test_idempotent_retry_without_double_debit_even_at_zero_balance() -> None:
    led = _funded_ledger()
    # Drain alice completely to 0
    r1 = led.transfer("drain-1", "alice", "bob", Decimal("100.00"), "USD")
    assert led.balance("alice") == Decimal("0.00")
    assert led.balance("bob") == Decimal("100.00")
    # Retry with numerically equal Decimal("100.0") must succeed idempotently
    # even though alice's balance is now 0!
    r2 = led.transfer("drain-1", "alice", "bob", Decimal("100.0"), "USD")
    assert r2 == r1
    assert led.balance("alice") == Decimal("0.00")
    assert led.balance("bob") == Decimal("100.00")


def test_conflicting_tx_id_raises_value_error() -> None:
    led = _funded_ledger()
    led.transfer("tx-1", "alice", "bob", Decimal("20.00"), "USD")
    with pytest.raises(ValueError):
        led.transfer("tx-1", "alice", "bob", Decimal("25.00"), "USD")
    with pytest.raises(ValueError):
        led.transfer("tx-1", "alice", "treasury", Decimal("20.00"), "USD")
    with pytest.raises(ValueError):
        led.transfer("tx-1", "bob", "alice", Decimal("20.00"), "USD")
    assert led.balance("alice") == Decimal("80.00")
    assert led.balance("bob") == Decimal("20.00")


def test_currency_mismatch_rejected() -> None:
    led = _funded_ledger()
    led.create_account("euro_bob", "EUR")
    with pytest.raises(ValueError):
        led.transfer("tx-fx-1", "alice", "euro_bob", Decimal("10.00"), "USD")
    with pytest.raises(ValueError):
        led.transfer("tx-fx-2", "alice", "bob", Decimal("10.00"), "EUR")
    assert led.balance("alice") == Decimal("100.00")
    assert led.balance("euro_bob") == Decimal("0")


def test_zero_negative_and_float_amount_rejected() -> None:
    led = _funded_ledger()
    for bad in (Decimal("0"), Decimal("-5.00"), Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(ValueError):
            led.transfer("tx-bad", "alice", "bob", bad, "USD")
    with pytest.raises(ValueError):
        led.transfer("tx-float", "alice", "bob", 10.0, "USD")  # type: ignore[arg-type]
    assert led.balance("alice") == Decimal("100.00")


def test_self_transfer_rejected() -> None:
    led = _funded_ledger()
    with pytest.raises(ValueError):
        led.transfer("tx-self", "alice", "alice", Decimal("10.00"), "USD")
    with pytest.raises(ValueError):
        led.transfer("tx-self-od", "treasury", "treasury", Decimal("10.00"), "USD")
    assert led.balance("alice") == Decimal("100.00")


def test_overdraft_blocked_unless_allowed_and_failed_tx_not_poisoned() -> None:
    led = _funded_ledger()
    # Bob has 0 and allow_overdraft=False
    with pytest.raises(ValueError):
        led.transfer("tx-od", "bob", "alice", Decimal("10.00"), "USD")
    assert led.balance("bob") == Decimal("0")
    # Fund bob, then retry the same tx_id: must succeed because prior attempt failed
    led.transfer("fund-bob", "treasury", "bob", Decimal("25.00"), "USD")
    receipt = led.transfer("tx-od", "bob", "alice", Decimal("10.00"), "USD")
    assert receipt.tx_id == "tx-od"
    assert led.balance("bob") == Decimal("15.00")
    assert led.balance("alice") == Decimal("110.00")
    # Unknown account raises KeyError
    with pytest.raises(KeyError):
        led.balance("nonexistent")
    with pytest.raises(KeyError):
        led.transfer("tx-missing", "alice", "nonexistent", Decimal("1.00"), "USD")


def test_conservation_of_total_balance_across_operations() -> None:
    led = _funded_ledger()
    led.create_account("carol", "USD")
    accounts = ("treasury", "alice", "bob", "carol")

    led.transfer("t1", "alice", "bob", Decimal("12.34"), "USD")
    led.transfer("t2", "bob", "carol", Decimal("5.67"), "USD")
    led.transfer("t1", "alice", "bob", Decimal("12.34"), "USD")  # idempotent retry
    with pytest.raises(ValueError):
        led.transfer("t3", "carol", "alice", Decimal("999.00"), "USD")  # overdraft fail
    with pytest.raises(ValueError):
        led.transfer("t2", "bob", "carol", Decimal("9.99"), "USD")  # conflict fail

    total = sum((led.balance(a) for a in accounts), Decimal("0"))
    assert total == Decimal("0")
