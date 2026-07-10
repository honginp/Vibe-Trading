"""Pure state and risk contracts for historical USD-M perpetual backtests.

The model is deliberately account-local and deterministic.  It does not read
live exchange state, model open orders, or store mutable mark prices on
positions.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Literal

import pandas as pd


MarginMode = Literal["isolated", "cross"]
TerminalStatus = Literal["active", "completed", "account_liquidation"]


def _require_finite(name: str, value: float, *, positive: bool = False) -> None:
    if not math.isfinite(value) or (positive and value <= 0):
        qualifier = "positive and finite" if positive else "finite"
        raise ValueError(f"{name} must be {qualifier}")


def _timestamp(value: pd.Timestamp, name: str) -> pd.Timestamp:
    timestamp = pd.Timestamp(value)
    if pd.isna(timestamp):
        raise ValueError(f"{name} must be a valid timestamp")
    return timestamp


@dataclass(frozen=True)
class MaintenanceBracket:
    """One symbol-specific maintenance-margin bracket."""

    notional_cap: float
    maintenance_rate: float
    cumulative_maintenance_amount: float

    def __post_init__(self) -> None:
        _require_finite("notional_cap", self.notional_cap, positive=True)
        _require_finite("maintenance_rate", self.maintenance_rate)
        _require_finite(
            "cumulative_maintenance_amount", self.cumulative_maintenance_amount
        )
        if self.maintenance_rate < 0:
            raise ValueError("maintenance_rate must be non-negative")
        if self.cumulative_maintenance_amount < 0:
            raise ValueError("cumulative_maintenance_amount must be non-negative")


@dataclass(frozen=True)
class MaintenanceSchedule:
    """Versioned, content-addressed maintenance brackets for one symbol."""

    symbol: str
    version: str
    config_hash: str
    brackets: tuple[MaintenanceBracket, ...]

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ValueError("symbol must not be empty")
        if not self.version:
            raise ValueError("version must not be empty")
        if not self.brackets:
            raise ValueError("brackets must not be empty")
        caps = [bracket.notional_cap for bracket in self.brackets]
        if any(current <= previous for previous, current in zip(caps, caps[1:])):
            raise ValueError("notional caps must be strictly increasing")
        if len(self.config_hash) != 64:
            raise ValueError("config_hash must be a SHA-256 hex digest")
        try:
            int(self.config_hash, 16)
        except ValueError as exc:
            raise ValueError("config_hash must be a SHA-256 hex digest") from exc

    @classmethod
    def create(
        cls,
        symbol: str,
        version: str,
        brackets: tuple[MaintenanceBracket, ...],
    ) -> MaintenanceSchedule:
        """Build a schedule with a stable hash of its full configuration."""
        payload = {
            "symbol": symbol,
            "version": version,
            "brackets": [
                {
                    "notional_cap": bracket.notional_cap,
                    "maintenance_rate": bracket.maintenance_rate,
                    "cumulative_maintenance_amount": (
                        bracket.cumulative_maintenance_amount
                    ),
                }
                for bracket in brackets
            ],
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        config_hash = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        return cls(symbol, version, config_hash, brackets)


@dataclass(frozen=True)
class PositionState:
    """Exchange-independent open-position accounting state."""

    symbol: str
    quantity: float
    entry_price: float
    leverage: float
    accumulated_entry_fee: float
    isolated_margin: float | None

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ValueError("symbol must not be empty")
        _require_finite("quantity", self.quantity)
        if self.quantity == 0:
            raise ValueError("quantity must be non-zero")
        _require_finite("entry_price", self.entry_price, positive=True)
        _require_finite("leverage", self.leverage, positive=True)
        _require_finite("accumulated_entry_fee", self.accumulated_entry_fee)
        if self.accumulated_entry_fee < 0:
            raise ValueError("accumulated_entry_fee must be non-negative")
        if self.isolated_margin is not None:
            _require_finite("isolated_margin", self.isolated_margin, positive=True)


@dataclass(frozen=True)
class AccountState:
    """Single-asset USDT account state without open-order margin."""

    wallet_balance: float
    positions: tuple[PositionState, ...]
    margin_mode: MarginMode
    terminal_status: TerminalStatus = "active"

    def __post_init__(self) -> None:
        _require_finite("wallet_balance", self.wallet_balance)
        if self.margin_mode not in {"isolated", "cross"}:
            raise ValueError("margin_mode must be 'isolated' or 'cross'")
        if self.terminal_status not in {"active", "completed", "account_liquidation"}:
            raise ValueError("unsupported terminal_status")
        symbols = [position.symbol for position in self.positions]
        if len(symbols) != len(set(symbols)):
            raise ValueError("duplicate position symbol")


@dataclass(frozen=True)
class ExecutionFrame:
    """Normal market-fill input, separate from exchange mark prices."""

    timestamp: pd.Timestamp
    execution_open: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "timestamp", _timestamp(self.timestamp, "timestamp"))
        _require_finite("execution_open", self.execution_open, positive=True)


@dataclass(frozen=True)
class MarketRiskFrame:
    """Immutable mark, funding, bracket, provenance, and fidelity input."""

    timestamp: pd.Timestamp
    mark_open: float
    mark_high: float
    mark_low: float
    mark_close: float
    funding_rate: float | None
    funding_settlement_time: pd.Timestamp | None
    schedule: MaintenanceSchedule
    source: str
    fidelity_flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        timestamp = _timestamp(self.timestamp, "timestamp")
        object.__setattr__(self, "timestamp", timestamp)
        for name in ("mark_open", "mark_high", "mark_low", "mark_close"):
            _require_finite(name, getattr(self, name), positive=True)
        if self.mark_high < max(self.mark_open, self.mark_low, self.mark_close):
            raise ValueError("mark_high must contain the mark OHLC range")
        if self.mark_low > min(self.mark_open, self.mark_high, self.mark_close):
            raise ValueError("mark_low must contain the mark OHLC range")
        has_rate = self.funding_rate is not None
        has_settlement = self.funding_settlement_time is not None
        if has_rate != has_settlement:
            raise ValueError("funding rate and settlement timestamp must be paired")
        if self.funding_rate is not None:
            _require_finite("funding_rate", self.funding_rate)
            settlement = _timestamp(
                self.funding_settlement_time, "funding_settlement_time"
            )
            if settlement != timestamp:
                raise ValueError("funding settlement timestamp must match frame timestamp")
            object.__setattr__(self, "funding_settlement_time", settlement)
        if not self.source:
            raise ValueError("source must not be empty")
        if len(self.fidelity_flags) != len(set(self.fidelity_flags)):
            raise ValueError("fidelity_flags must not contain duplicates")
