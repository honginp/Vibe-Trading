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


@dataclass(frozen=True)
class PositionRisk:
    """One position's contribution to an account risk decision."""

    symbol: str
    mark_price: float
    notional: float
    unrealized_pnl: float
    initial_margin: float
    maintenance_margin: float
    margin_balance: float | None


@dataclass(frozen=True)
class RiskSnapshot:
    """Deterministic risk calculation before any liquidation fill occurs."""

    margin_balance: float
    initial_margin: float
    maintenance_margin: float
    available_balance: float
    per_position: tuple[PositionRisk, ...]
    status: Literal["healthy", "position_liquidation", "account_liquidation"]
    liquidation_targets: tuple[str, ...]
    fidelity_flags: tuple[str, ...]


def _select_mark_price(
    position: PositionState,
    frame: MarketRiskFrame,
    price_field: str,
) -> float:
    if price_field == "adverse":
        return frame.mark_low if position.quantity > 0 else frame.mark_high
    if price_field not in {"mark_open", "mark_high", "mark_low", "mark_close"}:
        raise ValueError(f"unsupported risk price field: {price_field}")
    return float(getattr(frame, price_field))


def _frame_for(
    position: PositionState,
    frames: dict[str, MarketRiskFrame],
) -> MarketRiskFrame:
    try:
        frame = frames[position.symbol]
    except KeyError as exc:
        raise ValueError(f"missing risk frame for {position.symbol}") from exc
    if frame.schedule.symbol != position.symbol:
        raise ValueError(
            f"maintenance schedule symbol {frame.schedule.symbol} does not match "
            f"position {position.symbol}"
        )
    return frame


def maintenance_margin(
    position: PositionState,
    mark_price: float,
    schedule: MaintenanceSchedule,
) -> float:
    """Return symbol maintenance using the configured bracket formula."""
    if schedule.symbol != position.symbol:
        raise ValueError("maintenance schedule symbol does not match position")
    _require_finite("mark_price", mark_price, positive=True)
    notional = abs(position.quantity) * mark_price
    for bracket in schedule.brackets:
        if notional <= bracket.notional_cap:
            return (
                notional * bracket.maintenance_rate
                - bracket.cumulative_maintenance_amount
            )
    raise ValueError(
        f"maintenance schedule for {position.symbol} does not cover "
        f"notional {notional}"
    )


def _position_risk(
    position: PositionState,
    frame: MarketRiskFrame,
    price_field: str,
    *,
    collateral: float | None,
) -> PositionRisk:
    mark_price = _select_mark_price(position, frame, price_field)
    unrealized = position.quantity * (mark_price - position.entry_price)
    notional = abs(position.quantity) * mark_price
    return PositionRisk(
        symbol=position.symbol,
        mark_price=mark_price,
        notional=notional,
        unrealized_pnl=unrealized,
        initial_margin=notional / position.leverage,
        maintenance_margin=maintenance_margin(position, mark_price, frame.schedule),
        margin_balance=None if collateral is None else collateral + unrealized,
    )


def evaluate_isolated(
    account: AccountState,
    frames: dict[str, MarketRiskFrame],
    price_field: str = "adverse",
) -> RiskSnapshot:
    """Evaluate each isolated position without cross-position collateral."""
    if account.margin_mode != "isolated":
        raise ValueError("evaluate_isolated requires an isolated account")

    contributions: list[PositionRisk] = []
    flags: set[str] = set()
    for position in account.positions:
        if position.isolated_margin is None:
            raise ValueError(f"isolated_margin is required for {position.symbol}")
        frame = _frame_for(position, frames)
        flags.update(frame.fidelity_flags)
        contributions.append(
            _position_risk(
                position,
                frame,
                price_field,
                collateral=position.isolated_margin,
            )
        )

    liquidation_targets = tuple(
        risk.symbol
        for risk in contributions
        if risk.margin_balance <= risk.maintenance_margin
    )
    total_unrealized = sum(risk.unrealized_pnl for risk in contributions)
    total_initial = sum(
        position.isolated_margin or 0.0 for position in account.positions
    )
    total_maintenance = sum(risk.maintenance_margin for risk in contributions)
    margin_balance = account.wallet_balance + total_unrealized
    return RiskSnapshot(
        margin_balance=margin_balance,
        initial_margin=total_initial,
        maintenance_margin=total_maintenance,
        available_balance=margin_balance - total_initial,
        per_position=tuple(contributions),
        status="position_liquidation" if liquidation_targets else "healthy",
        liquidation_targets=liquidation_targets,
        fidelity_flags=tuple(sorted(flags)),
    )


class CrossMarginRiskModel:
    """Single-asset USDT cross-margin account risk calculation.

    The model has no open-order margin.  It uses exactly:

    ``margin_balance = wallet_balance + total_unrealized_pnl``
    ``initial_margin = sum(position_initial_margin)``
    ``maintenance_margin = sum(maintenance_margin_per_position)``
    ``available_balance = margin_balance - initial_margin``
    """

    def evaluate(
        self,
        account: AccountState,
        frames: dict[str, MarketRiskFrame],
        price_field: str = "adverse",
    ) -> RiskSnapshot:
        if account.margin_mode != "cross":
            raise ValueError("CrossMarginRiskModel requires a cross account")
        if any(position.isolated_margin is not None for position in account.positions):
            raise ValueError("cross positions must not carry isolated_margin")

        contributions: list[PositionRisk] = []
        flags: set[str] = set()
        timestamps: set[pd.Timestamp] = set()
        for position in account.positions:
            frame = _frame_for(position, frames)
            timestamps.add(frame.timestamp)
            flags.update(frame.fidelity_flags)
            contributions.append(
                _position_risk(
                    position,
                    frame,
                    price_field,
                    collateral=None,
                )
            )

        if len(timestamps) > 1:
            raise ValueError("cross-margin risk frames must be timestamp synchronized")
        if price_field == "adverse" and len(contributions) > 1:
            flags.add("conservative_intrabar_assumption")

        total_unrealized = sum(risk.unrealized_pnl for risk in contributions)
        margin_balance = account.wallet_balance + total_unrealized
        initial_margin = sum(risk.initial_margin for risk in contributions)
        maintenance = sum(risk.maintenance_margin for risk in contributions)
        liquidated = bool(contributions) and margin_balance <= maintenance
        targets = (
            tuple(position.symbol for position in account.positions)
            if liquidated
            else ()
        )
        return RiskSnapshot(
            margin_balance=margin_balance,
            initial_margin=initial_margin,
            maintenance_margin=maintenance,
            available_balance=margin_balance - initial_margin,
            per_position=tuple(contributions),
            status="account_liquidation" if liquidated else "healthy",
            liquidation_targets=targets,
            fidelity_flags=tuple(sorted(flags)),
        )
