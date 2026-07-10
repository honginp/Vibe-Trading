from __future__ import annotations

from dataclasses import FrozenInstanceError

import pandas as pd
import pytest

from backtest.perpetual_risk import (
    AccountState,
    ExecutionFrame,
    MaintenanceBracket,
    MaintenanceSchedule,
    MarketRiskFrame,
    PositionState,
)


def _brackets() -> tuple[MaintenanceBracket, ...]:
    return (
        MaintenanceBracket(50_000.0, 0.004, 0.0),
        MaintenanceBracket(250_000.0, 0.005, 50.0),
    )


def _schedule(symbol: str = "BTC-USDT-PERP") -> MaintenanceSchedule:
    return MaintenanceSchedule.create(symbol, "2026-07-10", _brackets())


def test_schedule_hash_is_stable_and_sensitive_to_brackets() -> None:
    first = _schedule()
    second = _schedule()
    changed = MaintenanceSchedule.create(
        "BTC-USDT-PERP",
        "2026-07-10",
        (_brackets()[0], MaintenanceBracket(250_000.0, 0.006, 100.0)),
    )

    assert first.config_hash == second.config_hash
    assert len(first.config_hash) == 64
    assert changed.config_hash != first.config_hash


@pytest.mark.parametrize(
    "values",
    [
        (0.0, 0.004, 0.0),
        (50_000.0, -0.001, 0.0),
        (50_000.0, 0.004, -1.0),
    ],
)
def test_invalid_bracket_values_are_rejected(values: tuple[float, float, float]) -> None:
    with pytest.raises(ValueError):
        MaintenanceBracket(*values)


def test_schedule_requires_strictly_increasing_notional_caps() -> None:
    with pytest.raises(ValueError, match="strictly increasing"):
        MaintenanceSchedule.create(
            "BTC-USDT-PERP",
            "v1",
            (
                MaintenanceBracket(250_000.0, 0.005, 50.0),
                MaintenanceBracket(50_000.0, 0.004, 0.0),
            ),
        )


def test_position_uses_signed_quantity_and_never_stores_mark_price() -> None:
    position = PositionState(
        symbol="BTC-USDT-PERP",
        quantity=-0.5,
        entry_price=60_000.0,
        leverage=10.0,
        accumulated_entry_fee=15.0,
        isolated_margin=None,
    )

    assert position.quantity == -0.5
    assert not hasattr(position, "mark_price")
    with pytest.raises(FrozenInstanceError):
        position.quantity = 1.0  # type: ignore[misc]


@pytest.mark.parametrize("quantity", [0.0, float("nan"), float("inf")])
def test_position_rejects_invalid_quantity(quantity: float) -> None:
    with pytest.raises(ValueError, match="quantity"):
        PositionState("BTC-USDT-PERP", quantity, 60_000.0, 10.0, 0.0, None)


def test_account_validates_margin_mode_terminal_status_and_unique_symbols() -> None:
    position = PositionState("BTC-USDT-PERP", 0.1, 60_000.0, 10.0, 3.0, 600.0)
    account = AccountState(10_000.0, (position,), "isolated", "active")
    assert account.positions == (position,)

    with pytest.raises(ValueError, match="margin_mode"):
        AccountState(10_000.0, (), "portfolio", "active")
    with pytest.raises(ValueError, match="terminal_status"):
        AccountState(10_000.0, (), "cross", "position_liquidation")
    with pytest.raises(ValueError, match="duplicate"):
        AccountState(10_000.0, (position, position), "isolated", "active")


def test_execution_and_market_frames_have_distinct_price_contracts() -> None:
    timestamp = pd.Timestamp("2026-01-01T08:00:00Z")
    execution = ExecutionFrame(timestamp, execution_open=60_010.0)
    risk = MarketRiskFrame(
        timestamp=timestamp,
        mark_open=60_000.0,
        mark_high=61_000.0,
        mark_low=59_000.0,
        mark_close=60_500.0,
        funding_rate=0.0001,
        funding_settlement_time=timestamp,
        schedule=_schedule(),
        source="ccxt:binanceusdm",
        fidelity_flags=(),
    )

    assert execution.execution_open == 60_010.0
    assert not hasattr(execution, "mark_open")
    assert risk.mark_low == 59_000.0
    assert not hasattr(risk, "execution_open")


def test_frames_reject_invalid_prices_and_unpaired_funding_fields() -> None:
    timestamp = pd.Timestamp("2026-01-01T01:00:00Z")
    with pytest.raises(ValueError, match="execution_open"):
        ExecutionFrame(timestamp, execution_open=0.0)
    with pytest.raises(ValueError, match="funding"):
        MarketRiskFrame(
            timestamp=timestamp,
            mark_open=60_000.0,
            mark_high=61_000.0,
            mark_low=59_000.0,
            mark_close=60_500.0,
            funding_rate=0.0001,
            funding_settlement_time=None,
            schedule=_schedule(),
            source="ccxt:binanceusdm",
            fidelity_flags=(),
        )
