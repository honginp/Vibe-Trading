from __future__ import annotations

from dataclasses import FrozenInstanceError

import pandas as pd
import pytest

from backtest.perpetual_risk import (
    AccountState,
    CrossMarginRiskModel,
    ExecutionFrame,
    MaintenanceBracket,
    MaintenanceSchedule,
    MarketRiskFrame,
    PositionState,
    evaluate_isolated,
    maintenance_margin,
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


def _risk_frame(
    symbol: str,
    *,
    mark_open: float,
    mark_high: float,
    mark_low: float,
    mark_close: float,
) -> MarketRiskFrame:
    timestamp = pd.Timestamp("2026-01-01T01:00:00Z")
    return MarketRiskFrame(
        timestamp=timestamp,
        mark_open=mark_open,
        mark_high=mark_high,
        mark_low=mark_low,
        mark_close=mark_close,
        funding_rate=None,
        funding_settlement_time=None,
        schedule=_schedule(symbol),
        source="ccxt:binanceusdm",
        fidelity_flags=(),
    )


def test_maintenance_margin_uses_symbol_bracket_and_cumulative_amount() -> None:
    position = PositionState("BTC-USDT-PERP", 1.0, 40_000.0, 10.0, 0.0, 4_000.0)
    schedule = _schedule()

    assert maintenance_margin(position, 50_000.0, schedule) == pytest.approx(200.0)
    assert maintenance_margin(position, 50_001.0, schedule) == pytest.approx(
        50_001.0 * 0.005 - 50.0
    )


def test_maintenance_margin_rejects_notional_beyond_schedule() -> None:
    position = PositionState("BTC-USDT-PERP", 10.0, 40_000.0, 10.0, 0.0, 40_000.0)

    with pytest.raises(ValueError, match="does not cover"):
        maintenance_margin(position, 30_000.0, _schedule())


def test_isolated_liquidation_targets_only_breached_position() -> None:
    losing_long = PositionState(
        "BTC-USDT-PERP", 1.0, 60_000.0, 100.0, 30.0, 600.0
    )
    healthy_short = PositionState(
        "ETH-USDT-PERP", -10.0, 3_000.0, 10.0, 15.0, 3_000.0
    )
    account = AccountState(
        wallet_balance=20_000.0,
        positions=(losing_long, healthy_short),
        margin_mode="isolated",
        terminal_status="active",
    )
    frames = {
        "BTC-USDT-PERP": _risk_frame(
            "BTC-USDT-PERP",
            mark_open=60_000.0,
            mark_high=60_100.0,
            mark_low=59_500.0,
            mark_close=59_800.0,
        ),
        "ETH-USDT-PERP": _risk_frame(
            "ETH-USDT-PERP",
            mark_open=3_000.0,
            mark_high=3_010.0,
            mark_low=2_900.0,
            mark_close=2_950.0,
        ),
    }

    snapshot = evaluate_isolated(account, frames)

    assert snapshot.status == "position_liquidation"
    assert snapshot.liquidation_targets == ("BTC-USDT-PERP",)
    btc = snapshot.per_position[0]
    eth = snapshot.per_position[1]
    assert btc.mark_price == 59_500.0  # adverse mark_low for a long
    assert btc.margin_balance == pytest.approx(100.0)
    assert btc.maintenance_margin == pytest.approx(247.5)
    assert eth.mark_price == 3_010.0  # adverse mark_high for a short
    assert eth.margin_balance > eth.maintenance_margin


def test_isolated_evaluation_requires_isolated_account_and_margin() -> None:
    position = PositionState("BTC-USDT-PERP", 0.1, 60_000.0, 10.0, 0.0, None)
    frame = _risk_frame(
        "BTC-USDT-PERP",
        mark_open=60_000.0,
        mark_high=60_100.0,
        mark_low=59_900.0,
        mark_close=60_000.0,
    )

    with pytest.raises(ValueError, match="isolated_margin"):
        evaluate_isolated(
            AccountState(10_000.0, (position,), "isolated", "active"),
            {position.symbol: frame},
        )
    with pytest.raises(ValueError, match="isolated account"):
        evaluate_isolated(
            AccountState(10_000.0, (position,), "cross", "active"),
            {position.symbol: frame},
        )


def test_cross_margin_shares_profitable_pnl_across_symbols() -> None:
    losing_btc = PositionState("BTC-USDT-PERP", 1.0, 60_000.0, 100.0, 30.0, None)
    profitable_eth = PositionState("ETH-USDT-PERP", -10.0, 3_000.0, 10.0, 15.0, None)
    account = AccountState(
        wallet_balance=1_000.0,
        positions=(losing_btc, profitable_eth),
        margin_mode="cross",
        terminal_status="active",
    )
    frames = {
        "BTC-USDT-PERP": _risk_frame(
            "BTC-USDT-PERP",
            mark_open=60_000.0,
            mark_high=60_100.0,
            mark_low=59_500.0,
            mark_close=59_800.0,
        ),
        "ETH-USDT-PERP": _risk_frame(
            "ETH-USDT-PERP",
            mark_open=2_850.0,
            mark_high=2_900.0,
            mark_low=2_800.0,
            mark_close=2_850.0,
        ),
    }

    snapshot = CrossMarginRiskModel().evaluate(account, frames, "adverse")

    assert snapshot.status == "healthy"
    assert snapshot.liquidation_targets == ()
    assert snapshot.margin_balance == pytest.approx(1_500.0)
    assert snapshot.initial_margin == pytest.approx(3_495.0)
    assert snapshot.maintenance_margin == pytest.approx(363.5)
    assert snapshot.available_balance == pytest.approx(-1_995.0)
    assert snapshot.fidelity_flags == ("conservative_intrabar_assumption",)


def test_cross_threshold_liquidates_every_position_and_is_terminal() -> None:
    brackets = (MaintenanceBracket(1_000_000.0, 0.1, 0.0),)
    positions = (
        PositionState("BTC-USDT-PERP", 1.0, 100.0, 10.0, 0.0, None),
        PositionState("ETH-USDT-PERP", 1.0, 100.0, 10.0, 0.0, None),
    )
    timestamp = pd.Timestamp("2026-01-01T01:00:00Z")

    def frame(symbol: str, low: float) -> MarketRiskFrame:
        return MarketRiskFrame(
            timestamp=timestamp,
            mark_open=100.0,
            mark_high=100.0,
            mark_low=low,
            mark_close=low,
            funding_rate=None,
            funding_settlement_time=None,
            schedule=MaintenanceSchedule.create(symbol, "v1", brackets),
            source="synthetic",
            fidelity_flags=(),
        )

    snapshot = CrossMarginRiskModel().evaluate(
        AccountState(29.0, positions, "cross", "active"),
        {
            "BTC-USDT-PERP": frame("BTC-USDT-PERP", 90.0),
            "ETH-USDT-PERP": frame("ETH-USDT-PERP", 100.0),
        },
        "adverse",
    )

    assert snapshot.margin_balance == pytest.approx(19.0)
    assert snapshot.maintenance_margin == pytest.approx(19.0)
    assert snapshot.status == "account_liquidation"
    assert snapshot.liquidation_targets == ("BTC-USDT-PERP", "ETH-USDT-PERP")


def test_cross_evaluation_rejects_unsynchronized_frames() -> None:
    position = PositionState("BTC-USDT-PERP", 1.0, 60_000.0, 10.0, 0.0, None)
    other = PositionState("ETH-USDT-PERP", 1.0, 3_000.0, 10.0, 0.0, None)
    btc = _risk_frame(
        position.symbol,
        mark_open=60_000.0,
        mark_high=60_100.0,
        mark_low=59_900.0,
        mark_close=60_000.0,
    )
    eth = _risk_frame(
        other.symbol,
        mark_open=3_000.0,
        mark_high=3_010.0,
        mark_low=2_990.0,
        mark_close=3_000.0,
    )
    object.__setattr__(eth, "timestamp", eth.timestamp + pd.Timedelta(hours=1))

    with pytest.raises(ValueError, match="synchronized"):
        CrossMarginRiskModel().evaluate(
            AccountState(10_000.0, (position, other), "cross", "active"),
            {position.symbol: btc, other.symbol: eth},
            "mark_open",
        )
