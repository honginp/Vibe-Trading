"""Immutable point-in-time views for dynamic backtest strategies."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class DynamicPositionSnapshot:
    symbol: str
    signed_quantity: float
    entry_price: float
    leverage: float
    isolated_margin: float | None
    unrealized_pnl: float
    maintenance_margin: float
    margin_ratio: float | None
    bars_held: int


@dataclass(frozen=True)
class AccountSnapshot:
    timestamp: pd.Timestamp
    initial_capital: float
    wallet_balance: float
    equity: float
    total_unrealized_pnl: float
    available_balance: float
    margin_mode: str
    positions: tuple[DynamicPositionSnapshot, ...]
    funding_paid: float
    fees_paid: float
    realized_pnl: float


@dataclass(frozen=True)
class DynamicBarContext:
    timestamp: pd.Timestamp
    mark_open: tuple[tuple[str, float], ...]
