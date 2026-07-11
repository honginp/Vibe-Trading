from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pandas as pd
import pytest

from backtest.dynamic_signals import (
    AccountSnapshot,
    DynamicBarContext,
    DynamicPositionSnapshot,
)


def _position() -> DynamicPositionSnapshot:
    return DynamicPositionSnapshot(
        symbol="BTC-USDT-PERP",
        signed_quantity=0.2,
        entry_price=50_000.0,
        leverage=20.0,
        isolated_margin=500.0,
        unrealized_pnl=100.0,
        maintenance_margin=40.0,
        margin_ratio=15.0,
        bars_held=3,
    )


def test_dynamic_views_are_frozen_and_initial_capital_is_explicit() -> None:
    timestamp = pd.Timestamp("2026-01-01T01:00:00Z")
    position = _position()
    account = AccountSnapshot(
        timestamp=timestamp,
        initial_capital=10_000.0,
        wallet_balance=9_950.0,
        equity=10_050.0,
        total_unrealized_pnl=100.0,
        available_balance=9_550.0,
        margin_mode="isolated",
        positions=(position,),
        funding_paid=25.0,
        fees_paid=25.0,
        realized_pnl=100.0,
    )

    assert account.initial_capital == 10_000.0
    assert account.positions == (position,)
    with pytest.raises(FrozenInstanceError):
        account.equity = 0.0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        position.bars_held = 4  # type: ignore[misc]

    copied = replace(account, positions=(replace(position, signed_quantity=9.0),))
    assert copied.positions[0].signed_quantity == 9.0
    assert account.positions[0].signed_quantity == 0.2


def test_bar_context_contains_mark_open_only() -> None:
    context = DynamicBarContext(
        timestamp=pd.Timestamp("2026-01-01T01:00:00Z"),
        mark_open=(("BTC-USDT-PERP", 60_000.0),),
    )

    assert context.mark_open == (("BTC-USDT-PERP", 60_000.0),)
    for forbidden in (
        "execution_open",
        "mark_high",
        "mark_low",
        "mark_close",
        "funding_rate",
        "data",
    ):
        assert not hasattr(context, forbidden)
    with pytest.raises(FrozenInstanceError):
        context.mark_open = ()  # type: ignore[misc]
