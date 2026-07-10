"""Crypto perpetual-contract backtest engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from backtest.engines._market_hooks import (
    calc_crypto_funding_fee,
    check_crypto_liquidation,
)
from backtest.engines.base import BaseEngine
from backtest.perpetual_risk import (
    AccountState,
    CrossMarginRiskModel,
    ExecutionFrame,
    MaintenanceBracket,
    MaintenanceSchedule,
    MarketRiskFrame,
    PositionState,
    evaluate_isolated,
)


def _maintenance_schedules(config: dict) -> dict[str, MaintenanceSchedule]:
    schedules: dict[str, MaintenanceSchedule] = {}
    for symbol, raw in (config.get("maintenance_schedules") or {}).items():
        brackets = tuple(
            MaintenanceBracket(
                float(bracket["notional_cap"]),
                float(bracket["maintenance_rate"]),
                float(bracket["cumulative_maintenance_amount"]),
            )
            for bracket in raw.get("brackets", ())
        )
        schedule = MaintenanceSchedule.create(
            symbol, str(raw.get("version", "")), brackets
        )
        supplied_hash = raw.get("config_hash")
        if supplied_hash is not None and supplied_hash != schedule.config_hash:
            raise ValueError(f"maintenance config_hash mismatch for {symbol}")
        schedules[symbol] = schedule
    return schedules


class CryptoEngine(BaseEngine):
    """Crypto engine with a legacy path and opt-in strict USD-M risk path."""

    def __init__(self, config: dict):
        super().__init__(config)
        self.maker_rate: float = config.get("maker_rate", 0.0002)
        self.taker_rate: float = config.get("taker_rate", 0.0005)
        self.slippage_rate: float = config.get("slippage", 0.0005)
        self.funding_rate: float = config.get("funding_rate", 0.0001)
        self._funding_applied: set = set()
        self._funding_daily_done: set = set()

        self.perpetual_strict = bool(config.get("perpetual_strict", False))
        self.funding_mode = str(config.get("funding_mode", "fixed"))
        self.margin_mode = str(config.get("margin_mode", "isolated"))
        self.liquidation_fee_rate = float(config.get("liquidation_fee_rate", 0.0))
        self.events: list[dict[str, Any]] = []
        self.terminal_status = "active"
        self.funding_pnl = 0.0
        self.trading_fees = 0.0
        self.liquidation_fees = 0.0
        self.fidelity_flags: set[str] = set()
        self._strict_funding_applied: set[tuple[str, pd.Timestamp]] = set()
        self._blocked_symbols: set[str] = set()
        self._current_mark_prices: dict[str, float] = {}
        self._isolated_margins: dict[str, float] = {}
        self._schedules = (
            _maintenance_schedules(config) if self.perpetual_strict else {}
        )

        if self.perpetual_strict:
            if self.funding_mode != "data":
                raise ValueError("strict perpetual backtests require funding_mode='data'")
            if self.margin_mode not in {"isolated", "cross"}:
                raise ValueError("margin_mode must be 'isolated' or 'cross'")
            if self.liquidation_fee_rate < 0:
                raise ValueError("liquidation_fee_rate must be non-negative")
            interval = config.get("interval")
            if interval is not None:
                self._validate_strict_interval(str(interval))

    def _validate_strict_interval(self, interval: str) -> None:
        if self.default_leverage < 100:
            return
        try:
            resolution = pd.to_timedelta(interval)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid strict perpetual interval: {interval}") from exc
        if resolution <= pd.Timedelta(0):
            raise ValueError("strict perpetual interval must be positive")
        if resolution > pd.Timedelta(hours=1):
            raise ValueError(
                "strict 100x perpetual backtests require intervals of one hour or less"
            )
        if resolution == pd.Timedelta(hours=1):
            self.fidelity_flags.add(
                "one_hour_resolution_not_sequence_precision"
            )

    def run_backtest(self, config: dict, *args, **kwargs) -> dict[str, Any]:
        if self.perpetual_strict:
            self._validate_strict_interval(str(config.get("interval", "1D")))
        return super().run_backtest(config, *args, **kwargs)

    def can_execute(self, symbol: str, direction: int, bar: pd.Series) -> bool:
        """Crypto trades continuously; a liquidated symbol waits one bar."""
        return not (
            self.perpetual_strict
            and direction != 0
            and symbol in self._blocked_symbols
        )

    def round_size(self, raw_size: float, price: float) -> float:
        """Crypto supports fractional sizes, rounded to six decimals."""
        return round(max(raw_size, 0.0), 6)

    def calc_commission(
        self,
        size: float,
        price: float,
        _direction: int,
        is_open: bool,
    ) -> float:
        """PR 1-3 model market fills only, so entry and exit are taker fills."""
        return size * price * self.taker_rate

    def apply_slippage(self, price: float, direction: int) -> float:
        """Apply unfavorable execution slippage."""
        return price * (1 + direction * self.slippage_rate)

    def execution_open(self, bar: pd.Series) -> float:
        if self.perpetual_strict:
            if "execution_open" not in bar or pd.isna(bar["execution_open"]):
                raise ValueError("strict perpetual frame requires execution_open")
            return float(bar["execution_open"])
        return super().execution_open(bar)

    def on_bar(
        self, symbol: str, bar: pd.Series, timestamp: pd.Timestamp
    ) -> None:
        """Retain the legacy fixed-funding/close-liquidation behavior."""
        if self.perpetual_strict:
            return
        fee = calc_crypto_funding_fee(
            symbol,
            bar,
            timestamp,
            self.positions,
            self.funding_rate,
            self._funding_applied,
            self._funding_daily_done,
        )
        self.capital -= fee

        if check_crypto_liquidation(symbol, bar, self.positions):
            position = self.positions.get(symbol)
            if position is not None:
                mark_price = float(bar.get("close", position.entry_price))
                price = self.apply_slippage(mark_price, -position.direction)
                self._close_position(symbol, price, timestamp, "liquidation")

    def before_rebalance_bar(
        self,
        timestamp: pd.Timestamp,
        data_map: dict[str, pd.DataFrame],
        codes: list[str],
    ) -> bool:
        if not self.perpetual_strict:
            return super().before_rebalance_bar(timestamp, data_map, codes)
        self._blocked_symbols.clear()
        frames = self._risk_frames(timestamp, data_map, codes)
        self._current_mark_prices = {
            symbol: frame.mark_open for symbol, frame in frames.items()
        }
        self._apply_data_funding(timestamp, frames)
        return self._evaluate_and_liquidate(timestamp, frames, "mark_open")

    def after_rebalance_bar(
        self,
        timestamp: pd.Timestamp,
        data_map: dict[str, pd.DataFrame],
        codes: list[str],
    ) -> bool:
        if not self.perpetual_strict:
            return False
        frames = self._risk_frames(timestamp, data_map, codes)
        stop = self._evaluate_and_liquidate(timestamp, frames, "adverse")
        self._current_mark_prices = {
            symbol: frame.mark_close for symbol, frame in frames.items()
        }
        return stop

    def _risk_frames(
        self,
        timestamp: pd.Timestamp,
        data_map: dict[str, pd.DataFrame],
        codes: list[str],
    ) -> dict[str, MarketRiskFrame]:
        frames: dict[str, MarketRiskFrame] = {}
        for symbol in codes:
            if not symbol.endswith("-PERP"):
                raise ValueError("strict perpetual symbols must end in -PERP")
            if symbol not in self._schedules:
                raise ValueError(f"missing maintenance schedule for {symbol}")
            if timestamp not in data_map[symbol].index:
                raise ValueError(
                    f"strict perpetual timestamps are not synchronized: {symbol}"
                )
            bar = data_map[symbol].loc[timestamp]
            required = (
                "execution_open",
                "mark_open",
                "mark_high",
                "mark_low",
                "mark_close",
                "funding_rate",
                "funding_settlement_time",
            )
            missing = [field for field in required if field not in bar]
            if missing:
                raise ValueError(
                    f"strict perpetual frame missing {missing} for {symbol}"
                )
            ExecutionFrame(timestamp, float(bar["execution_open"]))
            rate = (
                None
                if pd.isna(bar["funding_rate"])
                else float(bar["funding_rate"])
            )
            settlement = (
                None
                if pd.isna(bar["funding_settlement_time"])
                else pd.Timestamp(bar["funding_settlement_time"])
            )
            if timestamp.hour in {0, 8, 16} and (rate is None or settlement is None):
                raise ValueError(
                    f"funding settlement data is required for {symbol} at {timestamp}"
                )
            frames[symbol] = MarketRiskFrame(
                timestamp=timestamp,
                mark_open=float(bar["mark_open"]),
                mark_high=float(bar["mark_high"]),
                mark_low=float(bar["mark_low"]),
                mark_close=float(bar["mark_close"]),
                funding_rate=rate,
                funding_settlement_time=settlement,
                schedule=self._schedules[symbol],
                source=str(self.config.get("source", "historical")),
                fidelity_flags=tuple(self.config.get("fidelity_flags", ())),
            )
        return frames

    def _account_state(self) -> AccountState:
        states: list[PositionState] = []
        locked_margin = 0.0
        for position in self.positions.values():
            base_margin = self._calc_margin(
                position.symbol,
                position.size,
                position.entry_price,
                position.leverage,
            )
            locked_margin += base_margin
            isolated_margin = None
            if self.margin_mode == "isolated":
                isolated_margin = self._isolated_margins.get(
                    position.symbol, base_margin
                )
            states.append(
                PositionState(
                    symbol=position.symbol,
                    quantity=position.direction * position.size,
                    entry_price=position.entry_price,
                    leverage=position.leverage,
                    accumulated_entry_fee=position.entry_commission,
                    isolated_margin=isolated_margin,
                )
            )
        return AccountState(
            wallet_balance=self.capital + locked_margin,
            positions=tuple(states),
            margin_mode=self.margin_mode,
            terminal_status=(
                "account_liquidation"
                if self.terminal_status == "account_liquidation"
                else "active"
            ),
        )

    def _apply_data_funding(
        self,
        timestamp: pd.Timestamp,
        frames: dict[str, MarketRiskFrame],
    ) -> None:
        for symbol, position in list(self.positions.items()):
            frame = frames[symbol]
            settlement = frame.funding_settlement_time
            if settlement is None or position.entry_time >= settlement:
                continue
            key = (symbol, settlement)
            if key in self._strict_funding_applied:
                continue
            self._strict_funding_applied.add(key)
            payment = (
                position.direction
                * position.size
                * frame.mark_open
                * float(frame.funding_rate)
            )
            self.capital -= payment
            self.funding_pnl -= payment
            if self.margin_mode == "isolated":
                self._isolated_margins[symbol] -= payment
            self.events.append(
                {
                    "type": "funding_payment",
                    "timestamp": timestamp,
                    "symbol": symbol,
                    "amount": payment,
                    "rate": frame.funding_rate,
                }
            )

    def _evaluate_and_liquidate(
        self,
        timestamp: pd.Timestamp,
        frames: dict[str, MarketRiskFrame],
        price_field: str,
    ) -> bool:
        account = self._account_state()
        active_frames = {
            position.symbol: frames[position.symbol]
            for position in account.positions
        }
        snapshot = (
            evaluate_isolated(account, active_frames, price_field)
            if self.margin_mode == "isolated"
            else CrossMarginRiskModel().evaluate(
                account, active_frames, price_field
            )
        )
        self.fidelity_flags.update(snapshot.fidelity_flags)
        self.events.append(
            {
                "type": "risk_snapshot",
                "timestamp": timestamp,
                "phase": (
                    "pre_execution" if price_field == "mark_open" else "post_execution"
                ),
                "status": snapshot.status,
                "margin_balance": snapshot.margin_balance,
                "initial_margin": snapshot.initial_margin,
                "maintenance_margin": snapshot.maintenance_margin,
                "available_balance": snapshot.available_balance,
                "liquidation_targets": snapshot.liquidation_targets,
                "fidelity_flags": snapshot.fidelity_flags,
            }
        )
        if snapshot.status == "healthy":
            return False

        risks = {risk.symbol: risk for risk in snapshot.per_position}
        if snapshot.status == "position_liquidation":
            for symbol in snapshot.liquidation_targets:
                self._liquidate_position(
                    symbol,
                    risks[symbol].mark_price,
                    timestamp,
                    "position_liquidation",
                )
                self._blocked_symbols.add(symbol)
                self.events.append(
                    {
                        "type": "position_liquidation",
                        "timestamp": timestamp,
                        "symbol": symbol,
                        "price": risks[symbol].mark_price,
                        "price_field": price_field,
                        "fidelity_flags": snapshot.fidelity_flags,
                    }
                )
            return False

        symbols = snapshot.liquidation_targets
        for symbol in symbols:
            self._liquidate_position(
                symbol,
                risks[symbol].mark_price,
                timestamp,
                "account_liquidation",
            )
        self.terminal_status = "account_liquidation"
        self.events.append(
            {
                "type": "account_liquidation",
                "timestamp": timestamp,
                "symbols": symbols,
                "margin_balance": snapshot.margin_balance,
                "maintenance_margin": snapshot.maintenance_margin,
                "price_field": price_field,
                "fidelity_flags": snapshot.fidelity_flags,
            }
        )
        self.events.append(
            {
                "type": "run_terminated",
                "timestamp": timestamp,
                "reason": "account_liquidation",
            }
        )
        return True

    def _liquidate_position(
        self,
        symbol: str,
        price: float,
        timestamp: pd.Timestamp,
        reason: str,
    ) -> None:
        position = self.positions.get(symbol)
        if position is None:
            return
        fee = position.size * price * self.liquidation_fee_rate
        self._close_position(symbol, price, timestamp, reason)
        self.capital -= fee
        self.liquidation_fees += fee

    def _rebalance(
        self,
        symbol: str,
        target_weight: float,
        df: pd.DataFrame | None,
        ts: pd.Timestamp,
        equity: float,
    ) -> None:
        before = self.positions.get(symbol)
        event_count = len(self.position_events)
        super()._rebalance(symbol, target_weight, df, ts, equity)
        after = self.positions.get(symbol)
        if not self.perpetual_strict:
            return
        adjustment_events = self.position_events[event_count:]
        if before is not None and adjustment_events:
            event = adjustment_events[-1]
            if after is not None and after.direction == before.direction:
                self.trading_fees += float(event["fee"])
                if self.margin_mode == "isolated":
                    old_margin = self._isolated_margins.get(
                        symbol,
                        self._calc_margin(
                            symbol,
                            before.size,
                            before.entry_price,
                            before.leverage,
                        ),
                    )
                    if event["type"] == "position_scaled_in":
                        added_margin = self._calc_margin(
                            symbol,
                            abs(float(event["delta_quantity"])),
                            float(event["price"]),
                            before.leverage,
                        )
                        self._isolated_margins[symbol] = old_margin + added_margin
                    else:
                        self._isolated_margins[symbol] = (
                            old_margin * after.size / before.size
                        )
            return
        if after is None or after is before:
            return
        margin = self._calc_margin(
            symbol, after.size, after.entry_price, after.leverage
        )
        if self.margin_mode == "isolated":
            self._isolated_margins[symbol] = margin
        self.trading_fees += after.entry_commission
        self.events.append(
            {
                "type": "market_fill",
                "timestamp": ts,
                "symbol": symbol,
                "action": "open",
                "price": after.entry_price,
                "quantity": after.direction * after.size,
                "fee": after.entry_commission,
            }
        )

    def _emit_position_event(self, event: dict) -> None:
        super()._emit_position_event(event)
        if self.perpetual_strict:
            self.events.append(dict(event))

    def _close_position(
        self,
        symbol: str,
        exit_price: float,
        exit_time: pd.Timestamp,
        reason: str,
    ) -> None:
        position = self.positions.get(symbol)
        if position is None:
            return
        exit_fee = self.calc_commission(
            position.size,
            exit_price,
            position.direction,
            is_open=False,
        )
        super()._close_position(symbol, exit_price, exit_time, reason)
        self._isolated_margins.pop(symbol, None)
        if self.perpetual_strict:
            self.trading_fees += exit_fee
            if reason not in {"position_liquidation", "account_liquidation"}:
                self.events.append(
                    {
                        "type": "market_fill",
                        "timestamp": exit_time,
                        "symbol": symbol,
                        "action": "close",
                        "price": exit_price,
                        "quantity": -position.direction * position.size,
                        "fee": exit_fee,
                        "reason": reason,
                    }
                )

    def _calc_equity(self, close_df: pd.DataFrame, ts: pd.Timestamp) -> float:
        if not self.perpetual_strict or not self._current_mark_prices:
            return super()._calc_equity(close_df, ts)
        equity = self.capital
        for symbol, position in self.positions.items():
            mark = self._current_mark_prices.get(symbol, position.entry_price)
            margin = self._calc_margin(
                symbol,
                position.size,
                position.entry_price,
                position.leverage,
            )
            equity += margin + self._calc_pnl(
                symbol,
                position.direction,
                position.size,
                position.entry_price,
                mark,
            )
        return equity

    def _execute_bars(self, *args, **kwargs) -> None:
        super()._execute_bars(*args, **kwargs)
        if self.perpetual_strict and self.terminal_status == "active":
            self.terminal_status = "completed"

    def _risk_summary(self) -> dict[str, Any]:
        schedules = {
            symbol: {
                "version": schedule.version,
                "config_hash": schedule.config_hash,
                "brackets": [
                    {
                        "notional_cap": bracket.notional_cap,
                        "maintenance_rate": bracket.maintenance_rate,
                        "cumulative_maintenance_amount": (
                            bracket.cumulative_maintenance_amount
                        ),
                    }
                    for bracket in schedule.brackets
                ],
            }
            for symbol, schedule in self._schedules.items()
        }
        return {
            "scope": "historical_backtest_only",
            "model_fidelity": (
                "simplified_backtest_model_not_identical_binance_liquidation_engine"
            ),
            "margin_mode": self.margin_mode,
            "funding_mode": self.funding_mode,
            "terminal_status": self.terminal_status,
            "funding_settlements": sum(
                event["type"] == "funding_payment" for event in self.events
            ),
            "funding_pnl": self.funding_pnl,
            "trading_fees": self.trading_fees,
            "liquidation_fees": self.liquidation_fees,
            "position_liquidation_count": sum(
                event["type"] == "position_liquidation" for event in self.events
            ),
            "account_liquidation_count": sum(
                event["type"] == "account_liquidation" for event in self.events
            ),
            "maintenance_schedules": schedules,
            "fidelity_flags": sorted(self.fidelity_flags),
            "fee_model": {
                "entry": "taker_rate",
                "exit": "taker_rate",
                "maker_rate_used": False,
                "funding_and_liquidation_fees_separate": True,
            },
            "assumptions": [
                "single_asset_usdt_collateral",
                "no_open_order_margin",
                "one_way_positions_only",
                "adverse_same_bar_extrema_may_not_be_simultaneous",
                "one_hour_is_a_resolution_ceiling_not_sequence_precision",
            ],
        }

    def _write_risk_artifacts(self, run_dir: Path, metrics: dict) -> None:
        if not self.perpetual_strict:
            return
        output = run_dir / "artifacts"
        output.mkdir(parents=True, exist_ok=True)
        summary = self._risk_summary()
        metrics["perpetual_risk"] = summary
        (output / "perpetual_risk.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        (output / "perpetual_events.json").write_text(
            json.dumps(self.events, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )

    def _write_artifacts(
        self,
        run_dir: Path,
        data_map: dict[str, pd.DataFrame],
        dates: pd.DatetimeIndex,
        equity_series: pd.Series,
        bench_equity: pd.Series,
        bench_ret: pd.Series,
        target_pos: pd.DataFrame,
        metrics: dict,
        codes: list[str],
    ) -> None:
        self._write_risk_artifacts(run_dir, metrics)
        super()._write_artifacts(
            run_dir,
            data_map,
            dates,
            equity_series,
            bench_equity,
            bench_ret,
            target_pos,
            metrics,
            codes,
        )
