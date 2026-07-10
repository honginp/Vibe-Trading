"""Tests for CryptoEngine market rules.

Validates:
  - 24/7 execution (no direction/time restrictions)
  - Fractional position sizing
  - Maker/Taker fee separation
  - Funding fee settlement (every 8 hours)
  - Forced liquidation (maintenance margin check)
  - Tiered maintenance margin rates
"""

from __future__ import annotations

import json
import math

import pandas as pd
import pytest

from backtest.engines.crypto import CryptoEngine
from backtest.engines._market_hooks import (
    FUNDING_HOURS as _FUNDING_HOURS,
    _maintenance_rate,
)
from backtest.models import Position


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_bar(close: float = 60000.0, open_: float | None = None) -> pd.Series:
    return pd.Series({"close": close, "open": open_ or close})


def _make_engine(**overrides) -> CryptoEngine:
    config = {
        "initial_cash": 100_000,
        "leverage": 10.0,
        "maker_rate": 0.0002,
        "taker_rate": 0.0005,
        "funding_rate": 0.0001,
    }
    config.update(overrides)
    return CryptoEngine(config)


# ---------------------------------------------------------------------------
# can_execute: no restrictions
# ---------------------------------------------------------------------------


class TestCanExecute:
    def test_long_allowed(self) -> None:
        engine = _make_engine()
        assert engine.can_execute("BTC-USDT", 1, _make_bar()) is True

    def test_short_allowed(self) -> None:
        engine = _make_engine()
        assert engine.can_execute("BTC-USDT", -1, _make_bar()) is True

    def test_close_allowed(self) -> None:
        engine = _make_engine()
        assert engine.can_execute("BTC-USDT", 0, _make_bar()) is True


# ---------------------------------------------------------------------------
# round_size: fractional
# ---------------------------------------------------------------------------


class TestRoundSize:
    def test_fractional_preserved(self) -> None:
        engine = _make_engine()
        assert engine.round_size(0.123456, 60000.0) == 0.123456

    def test_six_decimal_precision(self) -> None:
        engine = _make_engine()
        assert engine.round_size(0.1234567890, 60000.0) == pytest.approx(0.123457, abs=1e-7)

    def test_negative_clamps_to_zero(self) -> None:
        engine = _make_engine()
        assert engine.round_size(-0.5, 60000.0) == 0.0


# ---------------------------------------------------------------------------
# calc_commission: maker/taker
# ---------------------------------------------------------------------------


class TestCommission:
    def test_open_uses_taker(self) -> None:
        engine = _make_engine(taker_rate=0.0005, maker_rate=0.0002)
        comm = engine.calc_commission(1.0, 60000.0, 1, is_open=True)
        # 1 BTC × $60000 × 0.0005 = $30
        assert comm == pytest.approx(30.0)

    def test_close_uses_taker_for_market_fill(self) -> None:
        engine = _make_engine(taker_rate=0.0005, maker_rate=0.0002)
        comm = engine.calc_commission(1.0, 60000.0, 1, is_open=False)
        assert comm == pytest.approx(30.0)

    def test_entry_and_exit_market_fills_use_same_taker_rate(self) -> None:
        engine = _make_engine()
        open_comm = engine.calc_commission(1.0, 60000.0, 1, is_open=True)
        close_comm = engine.calc_commission(1.0, 60000.0, 1, is_open=False)
        assert open_comm == close_comm


# ---------------------------------------------------------------------------
# apply_slippage
# ---------------------------------------------------------------------------


class TestSlippage:
    def test_long_slippage_increases_price(self) -> None:
        engine = _make_engine(slippage=0.001)
        assert engine.apply_slippage(60000.0, 1) == pytest.approx(60060.0)

    def test_short_slippage_decreases_price(self) -> None:
        engine = _make_engine(slippage=0.001)
        assert engine.apply_slippage(60000.0, -1) == pytest.approx(59940.0)


# ---------------------------------------------------------------------------
# Funding fee
# ---------------------------------------------------------------------------


class TestFundingFee:
    def test_funding_deducted_at_settlement_hour(self) -> None:
        engine = _make_engine(funding_rate=0.0001)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        initial_capital = engine.capital
        bar = _make_bar(close=60000.0)
        ts = pd.Timestamp("2025-01-01 08:00:00")  # settlement hour
        engine.on_bar("BTC-USDT", bar, ts)
        # Long pays: 1.0 × 60000 × 0.0001 × 1(long) = $6
        assert engine.capital == pytest.approx(initial_capital - 6.0)

    def test_non_settlement_hour_applies_daily_fallback(self) -> None:
        """Non-settlement hour still applies funding once per day (daily bar support)."""
        engine = _make_engine(funding_rate=0.0001)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        initial_capital = engine.capital
        bar = _make_bar(close=60000.0)
        ts = pd.Timestamp("2025-01-01 05:00:00")  # not settlement hour
        engine.on_bar("BTC-USDT", bar, ts)
        # Daily fallback: applies once even at non-settlement hour
        assert engine.capital == pytest.approx(initial_capital - 6.0)

    def test_short_receives_funding(self) -> None:
        engine = _make_engine(funding_rate=0.0001)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", -1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        initial_capital = engine.capital
        bar = _make_bar(close=60000.0)
        ts = pd.Timestamp("2025-01-01 08:00:00")
        engine.on_bar("BTC-USDT", bar, ts)
        # Short: direction=-1, fee = notional × rate × direction = negative → capital increases
        assert engine.capital > initial_capital

    def test_no_double_settlement(self) -> None:
        engine = _make_engine(funding_rate=0.0001)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        bar = _make_bar(close=60000.0)
        ts = pd.Timestamp("2025-01-01 08:00:00")
        engine.on_bar("BTC-USDT", bar, ts)
        capital_after_first = engine.capital
        # Call again at same hour — should not deduct again
        engine.on_bar("BTC-USDT", bar, ts)
        assert engine.capital == capital_after_first

    def test_no_funding_without_position(self) -> None:
        engine = _make_engine()
        initial_capital = engine.capital
        bar = _make_bar()
        ts = pd.Timestamp("2025-01-01 08:00:00")
        engine.on_bar("BTC-USDT", bar, ts)
        assert engine.capital == initial_capital

    def test_daily_bars_apply_each_day(self) -> None:
        """Regression: daily bars (all hour=0) must apply funding every day, not just day 1."""
        engine = _make_engine(funding_rate=0.0001)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        bar = _make_bar(close=60000.0)
        initial = engine.capital

        # Day 1
        engine.on_bar("BTC-USDT", bar, pd.Timestamp("2025-01-01"))
        after_day1 = engine.capital
        assert after_day1 < initial  # fee deducted

        # Day 2 (same hour=0, different date)
        engine.on_bar("BTC-USDT", bar, pd.Timestamp("2025-01-02"))
        after_day2 = engine.capital
        assert after_day2 < after_day1  # fee deducted again

        # Day 3
        engine.on_bar("BTC-USDT", bar, pd.Timestamp("2025-01-03"))
        after_day3 = engine.capital
        assert after_day3 < after_day2  # fee deducted again

        # Each day: 1 × 60000 × 0.0001 = $6
        assert initial - after_day3 == pytest.approx(18.0)

    def test_multi_symbol_funding(self) -> None:
        """Each symbol gets independent funding settlement."""
        engine = _make_engine(funding_rate=0.0001)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        engine.positions["ETH-USDT"] = Position(
            "ETH-USDT", 1, 3000.0, pd.Timestamp("2025-01-01"), 10.0, leverage=10.0,
        )
        initial = engine.capital
        bar_btc = _make_bar(close=60000.0)
        bar_eth = _make_bar(close=3000.0)
        ts = pd.Timestamp("2025-01-01 08:00:00")

        engine.on_bar("BTC-USDT", bar_btc, ts)
        after_btc = engine.capital
        engine.on_bar("ETH-USDT", bar_eth, ts)
        after_both = engine.capital

        # BTC: 1 × 60000 × 0.0001 = $6
        # ETH: 10 × 3000 × 0.0001 = $3
        assert initial - after_btc == pytest.approx(6.0)
        assert initial - after_both == pytest.approx(9.0)

    def test_funding_hours_correct(self) -> None:
        assert _FUNDING_HOURS == {0, 8, 16}


# ---------------------------------------------------------------------------
# Liquidation
# ---------------------------------------------------------------------------


class TestLiquidation:
    def test_liquidation_on_large_loss(self) -> None:
        """Position wiped when equity drops below maintenance margin."""
        engine = _make_engine(leverage=10.0)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        # Margin = 1.0 × 60000 / 10 = $6000
        # If price drops to 54500: unrealized = 1 × (54500 - 60000) = -$5500
        # equity_in_pos = 6000 + (-5500) = $500
        # Notional = 1 × 54500 = 54500, maint_rate(54500) = 0.004
        # Maint margin = 54500 × 0.004 = $218
        # $500 > $218 → no liquidation

        # But if price drops to 54000:
        # unrealized = -6000, equity = 0 → clearly liquidated
        bar = _make_bar(close=54000.0)
        ts = pd.Timestamp("2025-01-02")
        engine.on_bar("BTC-USDT", bar, ts)
        assert "BTC-USDT" not in engine.positions
        assert len(engine.trades) == 1
        assert engine.trades[0].exit_reason == "liquidation"

    def test_no_liquidation_when_profitable(self) -> None:
        engine = _make_engine(leverage=10.0)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        bar = _make_bar(close=65000.0)
        ts = pd.Timestamp("2025-01-02")
        engine.on_bar("BTC-USDT", bar, ts)
        assert "BTC-USDT" in engine.positions

    def test_no_liquidation_for_spot(self) -> None:
        """Spot (leverage=1) should never get liquidated."""
        engine = _make_engine(leverage=1.0)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", 1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=1.0,
        )
        bar = _make_bar(close=30000.0)  # 50% drop
        ts = pd.Timestamp("2025-01-02")
        engine.on_bar("BTC-USDT", bar, ts)
        assert "BTC-USDT" in engine.positions

    def test_short_liquidation(self) -> None:
        """Short position liquidated when price rises sharply."""
        engine = _make_engine(leverage=10.0)
        engine.positions["BTC-USDT"] = Position(
            "BTC-USDT", -1, 60000.0, pd.Timestamp("2025-01-01"), 1.0, leverage=10.0,
        )
        # Margin = $6000, unrealized = -1 × 1 × (66500 - 60000) = -$6500
        # equity_in_pos = 6000 - 6500 = -$500 < 0 → liquidated
        bar = _make_bar(close=66500.0)
        ts = pd.Timestamp("2025-01-02")
        engine.on_bar("BTC-USDT", bar, ts)
        assert "BTC-USDT" not in engine.positions


# ---------------------------------------------------------------------------
# Tiered maintenance margin
# ---------------------------------------------------------------------------


class TestMaintenanceRate:
    def test_small_position(self) -> None:
        assert _maintenance_rate(50_000) == 0.004

    def test_medium_position(self) -> None:
        assert _maintenance_rate(300_000) == 0.006

    def test_large_position(self) -> None:
        assert _maintenance_rate(2_000_000) == 0.02

    def test_tier_boundaries(self) -> None:
        assert _maintenance_rate(100_000) == 0.004
        assert _maintenance_rate(100_001) == 0.006

    def test_maximum_tier(self) -> None:
        assert _maintenance_rate(100_000_000) == 0.10


# ---------------------------------------------------------------------------
# Strict historical USD-M event order
# ---------------------------------------------------------------------------


def _strict_engine(margin_mode: str, **overrides) -> CryptoEngine:
    bracket = {
        "notional_cap": 1_000_000.0,
        "maintenance_rate": 0.004,
        "cumulative_maintenance_amount": 0.0,
    }
    config = {
        "initial_cash": 1_000.0,
        "leverage": 100.0,
        "maker_rate": 0.0002,
        "taker_rate": 0.0,
        "slippage": 0.0,
        "perpetual_strict": True,
        "funding_mode": "data",
        "margin_mode": margin_mode,
        "liquidation_fee_rate": 0.0,
        "maintenance_schedules": {
            symbol: {"version": "test-v1", "brackets": [bracket]}
            for symbol in ("BTC-USDT-PERP", "ETH-USDT-PERP")
        },
    }
    config.update(overrides)
    return CryptoEngine(config)


def _strict_frame(
    index: pd.DatetimeIndex,
    *,
    execution_open: list[float],
    mark_open: list[float],
    mark_high: list[float],
    mark_low: list[float],
    mark_close: list[float],
    funding_rate: list[float | None] | None = None,
    settlements: list[pd.Timestamp | None] | None = None,
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": execution_open,
            "high": mark_high,
            "low": mark_low,
            "close": mark_close,
            "volume": [1.0] * len(index),
            "execution_open": execution_open,
            "mark_open": mark_open,
            "mark_high": mark_high,
            "mark_low": mark_low,
            "mark_close": mark_close,
            "funding_rate": funding_rate or [None] * len(index),
            "funding_settlement_time": settlements or [None] * len(index),
        },
        index=index,
    )


def _execute_strict(
    engine: CryptoEngine,
    data_map: dict[str, pd.DataFrame],
    targets: pd.DataFrame,
) -> None:
    close = pd.DataFrame(
        {symbol: frame["close"] for symbol, frame in data_map.items()},
        index=targets.index,
    )
    engine._execute_bars(
        targets.index, data_map, close, targets, list(targets.columns)
    )


class TestStrictPerpetualEventOrder:
    def test_execution_open_is_used_and_both_market_fills_are_taker(self) -> None:
        index = pd.DatetimeIndex([pd.Timestamp("2026-01-01T01:00:00Z")])
        frame = _strict_frame(
            index,
            execution_open=[60_123.0],
            mark_open=[60_000.0],
            mark_high=[60_050.0],
            mark_low=[59_950.0],
            mark_close=[60_000.0],
        )
        frame["open"] = 1.0
        engine = _strict_engine("isolated", leverage=10.0, taker_rate=0.001)

        _execute_strict(
            engine,
            {"BTC-USDT-PERP": frame},
            pd.DataFrame({"BTC-USDT-PERP": [1.0]}, index=index),
        )

        trade = engine.trades[0]
        assert trade.entry_price == 60_123.0
        expected_entry = trade.size * trade.entry_price * 0.001
        expected_exit = trade.size * trade.exit_price * 0.001
        assert trade.commission == pytest.approx(expected_entry + expected_exit)

    def test_funding_applies_only_to_position_open_before_settlement(self) -> None:
        index = pd.DatetimeIndex(
            [
                pd.Timestamp("2026-01-01T00:00:00Z"),
                pd.Timestamp("2026-01-01T08:00:00Z"),
            ]
        )
        frame = _strict_frame(
            index,
            execution_open=[60_000.0, 60_000.0],
            mark_open=[60_000.0, 60_000.0],
            mark_high=[60_100.0, 60_100.0],
            mark_low=[59_900.0, 59_900.0],
            mark_close=[60_000.0, 60_000.0],
            funding_rate=[0.001, 0.001],
            settlements=[index[0], index[1]],
        )
        engine = _strict_engine("isolated", leverage=10.0)

        _execute_strict(
            engine,
            {"BTC-USDT-PERP": frame},
            pd.DataFrame({"BTC-USDT-PERP": [1.0, 1.0]}, index=index),
        )

        funding = [event for event in engine.events if event["type"] == "funding_payment"]
        assert len(funding) == 1
        assert funding[0]["timestamp"] == index[1]
        assert funding[0]["amount"] > 0

    def test_isolated_liquidation_closes_one_position_and_run_continues(self) -> None:
        index = pd.date_range("2026-01-01 01:00", periods=3, freq="h", tz="UTC")
        btc = _strict_frame(
            index,
            execution_open=[60_000.0] * 3,
            mark_open=[60_000.0] * 3,
            mark_high=[60_100.0] * 3,
            mark_low=[59_950.0, 59_000.0, 59_900.0],
            mark_close=[60_000.0, 59_500.0, 60_000.0],
        )
        eth = _strict_frame(
            index,
            execution_open=[3_000.0] * 3,
            mark_open=[3_000.0] * 3,
            mark_high=[3_010.0] * 3,
            mark_low=[2_995.0] * 3,
            mark_close=[3_000.0] * 3,
        )
        targets = pd.DataFrame(
            {
                "BTC-USDT-PERP": [0.5, 0.5, 0.0],
                "ETH-USDT-PERP": [0.5, 0.5, 0.5],
            },
            index=index,
        )
        engine = _strict_engine("isolated")

        _execute_strict(engine, {"BTC-USDT-PERP": btc, "ETH-USDT-PERP": eth}, targets)

        liquidations = [
            event for event in engine.events if event["type"] == "position_liquidation"
        ]
        assert [event["symbol"] for event in liquidations] == ["BTC-USDT-PERP"]
        assert liquidations[0]["timestamp"] == index[1]
        assert engine.terminal_status == "completed"
        assert len(engine.equity_snapshots) == 3
        eth_trade = next(trade for trade in engine.trades if trade.symbol == "ETH-USDT-PERP")
        assert eth_trade.exit_reason == "end_of_backtest"
        assert eth_trade.exit_time == index[2]

    def test_cross_liquidation_closes_all_positions_and_stops_run(self) -> None:
        index = pd.date_range("2026-01-01 01:00", periods=3, freq="h", tz="UTC")
        btc = _strict_frame(
            index,
            execution_open=[60_000.0] * 3,
            mark_open=[60_000.0] * 3,
            mark_high=[60_100.0] * 3,
            mark_low=[59_950.0, 58_000.0, 60_000.0],
            mark_close=[60_000.0] * 3,
        )
        eth = _strict_frame(
            index,
            execution_open=[3_000.0] * 3,
            mark_open=[3_000.0] * 3,
            mark_high=[3_010.0] * 3,
            mark_low=[2_995.0, 2_940.0, 3_000.0],
            mark_close=[3_000.0] * 3,
        )
        targets = pd.DataFrame(
            {
                "BTC-USDT-PERP": [0.5, 0.5, 0.5],
                "ETH-USDT-PERP": [0.5, 0.5, 0.5],
            },
            index=index,
        )
        engine = _strict_engine("cross")

        _execute_strict(engine, {"BTC-USDT-PERP": btc, "ETH-USDT-PERP": eth}, targets)

        liquidations = [
            event for event in engine.events if event["type"] == "account_liquidation"
        ]
        assert len(liquidations) == 1
        assert liquidations[0]["timestamp"] == index[1]
        assert engine.terminal_status == "account_liquidation"
        assert len(engine.equity_snapshots) == 2
        assert {trade.exit_reason for trade in engine.trades} == {"account_liquidation"}
        assert not engine.positions


class TestStrictPerpetualFidelity:
    @pytest.mark.parametrize("interval", ["1D", "4h", "61min"])
    def test_strict_100x_rejects_intervals_above_one_hour(self, interval: str) -> None:
        with pytest.raises(ValueError, match="one hour"):
            _strict_engine("cross", interval=interval)

    def test_strict_100x_accepts_one_hour_as_resolution_ceiling(self) -> None:
        engine = _strict_engine("cross", interval="1h")
        assert "one_hour_resolution_not_sequence_precision" in engine.fidelity_flags

    def test_strict_settlement_requires_rate_and_timestamp(self) -> None:
        index = pd.DatetimeIndex([pd.Timestamp("2026-01-01T08:00:00Z")])
        frame = _strict_frame(
            index,
            execution_open=[60_000.0],
            mark_open=[60_000.0],
            mark_high=[60_100.0],
            mark_low=[59_900.0],
            mark_close=[60_000.0],
        )

        with pytest.raises(ValueError, match="funding settlement"):
            _strict_engine("isolated").before_rebalance_bar(
                index[0], {"BTC-USDT-PERP": frame}, ["BTC-USDT-PERP"]
            )

    def test_strict_rejects_missing_mark_and_unsynchronized_symbols(self) -> None:
        index = pd.DatetimeIndex([pd.Timestamp("2026-01-01T01:00:00Z")])
        btc = _strict_frame(
            index,
            execution_open=[60_000.0],
            mark_open=[60_000.0],
            mark_high=[60_100.0],
            mark_low=[59_900.0],
            mark_close=[60_000.0],
        ).drop(columns="mark_low")
        eth = _strict_frame(
            pd.DatetimeIndex([index[0] + pd.Timedelta(hours=1)]),
            execution_open=[3_000.0],
            mark_open=[3_000.0],
            mark_high=[3_010.0],
            mark_low=[2_990.0],
            mark_close=[3_000.0],
        )
        engine = _strict_engine("cross")

        with pytest.raises(ValueError, match="mark_low"):
            engine.before_rebalance_bar(
                index[0], {"BTC-USDT-PERP": btc}, ["BTC-USDT-PERP"]
            )
        with pytest.raises(ValueError, match="not synchronized"):
            engine.before_rebalance_bar(
                index[0],
                {"BTC-USDT-PERP": btc.assign(mark_low=59_900.0), "ETH-USDT-PERP": eth},
                ["BTC-USDT-PERP", "ETH-USDT-PERP"],
            )

    def test_risk_artifacts_separate_fees_and_record_schedule_hash(
        self, tmp_path
    ) -> None:
        index = pd.DatetimeIndex([pd.Timestamp("2026-01-01T01:00:00Z")])
        frame = _strict_frame(
            index,
            execution_open=[60_000.0],
            mark_open=[60_000.0],
            mark_high=[60_100.0],
            mark_low=[59_900.0],
            mark_close=[60_000.0],
        )
        engine = _strict_engine("isolated", interval="1h")
        _execute_strict(
            engine,
            {"BTC-USDT-PERP": frame},
            pd.DataFrame({"BTC-USDT-PERP": [1.0]}, index=index),
        )

        metrics: dict = {}
        engine._write_risk_artifacts(tmp_path, metrics)

        summary = json.loads(
            (tmp_path / "artifacts" / "perpetual_risk.json").read_text("utf-8")
        )
        events = json.loads(
            (tmp_path / "artifacts" / "perpetual_events.json").read_text("utf-8")
        )
        assert summary["margin_mode"] == "isolated"
        assert summary["trading_fees"] == pytest.approx(engine.trading_fees)
        assert summary["funding_pnl"] == 0.0
        assert summary["liquidation_fees"] == 0.0
        assert len(summary["maintenance_schedules"]["BTC-USDT-PERP"]["config_hash"]) == 64
        assert any(event["type"] == "risk_snapshot" for event in events)
        assert metrics["perpetual_risk"]["terminal_status"] == "completed"


class TestPositionScaleInAccounting:
    def test_scale_in_uses_delta_margin_fee_and_weighted_entry(self) -> None:
        index = pd.DatetimeIndex(
            [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")]
        )
        frame = pd.DataFrame(
            {"open": [100.0, 120.0], "close": [100.0, 120.0]}, index=index
        )
        engine = _make_engine(
            initial_cash=10_000.0,
            leverage=10.0,
            taker_rate=0.001,
            slippage=0.0,
            position_adjustment="rebalance",
        )
        engine._rebalance("BTC-USDT", 0.5, frame, index[0], 10_000.0)
        before = engine.positions["BTC-USDT"]
        capital_before = engine.capital

        engine._rebalance("BTC-USDT", 0.8, frame, index[1], 10_000.0)

        after = engine.positions["BTC-USDT"]
        target_size = round(80_000.0 / 120.0, 6)
        delta = target_size - before.size
        expected_fee = delta * 120.0 * 0.001
        expected_margin = delta * 120.0 / 10.0
        expected_entry = (
            before.size * before.entry_price + delta * 120.0
        ) / target_size
        assert after.size == pytest.approx(target_size)
        assert after.entry_price == pytest.approx(expected_entry)
        assert after.entry_commission == pytest.approx(
            before.entry_commission + expected_fee
        )
        assert engine.capital == pytest.approx(
            capital_before - expected_margin - expected_fee
        )
        assert engine.position_events[-1]["delta_quantity"] == pytest.approx(delta)

    def test_scale_in_caps_delta_when_capital_is_insufficient(self) -> None:
        index = pd.DatetimeIndex(
            [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")]
        )
        frame = pd.DataFrame(
            {"open": [100.0, 100.0], "close": [100.0, 100.0]}, index=index
        )
        engine = _make_engine(
            initial_cash=10_000.0,
            leverage=10.0,
            taker_rate=0.001,
            slippage=0.0,
            position_adjustment="rebalance",
        )
        engine._rebalance("BTC-USDT", 0.9, frame, index[0], 10_000.0)
        engine._rebalance("BTC-USDT", 1.0, frame, index[1], 10_000.0)

        assert engine.capital >= 0.0
        assert engine.positions["BTC-USDT"].size < 1_000.0
        assert engine.position_events[-1]["type"] == "position_scaled_in"


class TestPositionScaleOutAccounting:
    def test_partial_scale_out_realizes_pnl_and_prorates_entry_fee(self) -> None:
        index = pd.DatetimeIndex(
            [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")]
        )
        frame = pd.DataFrame(
            {"open": [100.0, 120.0], "close": [100.0, 120.0]}, index=index
        )
        engine = _make_engine(
            initial_cash=10_000.0,
            leverage=10.0,
            taker_rate=0.001,
            slippage=0.0,
            position_adjustment="rebalance",
        )
        engine._rebalance("BTC-USDT", 0.8, frame, index[0], 10_000.0)
        before = engine.positions["BTC-USDT"]
        capital_before = engine.capital

        engine._bar_idx = 1
        engine._rebalance("BTC-USDT", 0.4, frame, index[1], 10_000.0)

        after = engine.positions["BTC-USDT"]
        target_size = round(40_000.0 / 120.0, 6)
        closed_size = before.size - target_size
        realized = closed_size * (120.0 - 100.0)
        released_margin = closed_size * 100.0 / 10.0
        exit_fee = closed_size * 120.0 * 0.001
        remaining_entry_fee = before.entry_commission * target_size / before.size
        assert after.size == pytest.approx(target_size)
        assert after.entry_price == before.entry_price
        assert after.entry_commission == pytest.approx(remaining_entry_fee)
        assert engine.capital == pytest.approx(
            capital_before + released_margin + realized - exit_fee
        )
        trade = engine.trades[-1]
        assert trade.size == pytest.approx(closed_size)
        assert trade.pnl == pytest.approx(realized)
        assert trade.commission == pytest.approx(
            before.entry_commission - remaining_entry_fee + exit_fee
        )
        assert trade.exit_reason == "position_scaled_out"
        event = engine.position_events[-1]
        assert event["type"] == "position_scaled_out"
        assert event["realized_pnl"] == pytest.approx(realized)

    def test_tiny_same_direction_target_fully_closes_without_zero_position(self) -> None:
        index = pd.DatetimeIndex(
            [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")]
        )
        frame = pd.DataFrame(
            {"open": [100.0, 100.0], "close": [100.0, 100.0]}, index=index
        )
        engine = _make_engine(
            initial_cash=10_000.0,
            leverage=10.0,
            taker_rate=0.001,
            slippage=0.0,
            position_adjustment="rebalance",
        )
        engine._rebalance("BTC-USDT", 0.5, frame, index[0], 10_000.0)
        engine._bar_idx = 1
        engine._rebalance("BTC-USDT", 1e-12, frame, index[1], 10_000.0)

        assert "BTC-USDT" not in engine.positions
        assert len(engine.trades) == 1
        assert engine.position_events[-1]["after_quantity"] == 0.0

    def test_direction_reversal_remains_full_close_then_open(self) -> None:
        index = pd.DatetimeIndex(
            [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")]
        )
        frame = pd.DataFrame(
            {"open": [100.0, 100.0], "close": [100.0, 100.0]}, index=index
        )
        engine = _make_engine(
            initial_cash=10_000.0,
            leverage=10.0,
            taker_rate=0.001,
            slippage=0.0,
            position_adjustment="rebalance",
        )
        engine._rebalance("BTC-USDT", 0.5, frame, index[0], 10_000.0)
        engine._bar_idx = 1
        engine._rebalance("BTC-USDT", -0.5, frame, index[1], 10_000.0)

        assert len(engine.trades) == 1
        assert engine.trades[0].size > 0
        assert engine.positions["BTC-USDT"].direction == -1
        assert engine.positions["BTC-USDT"].size > 0


def _bracket_jump_schedules() -> dict:
    return {
        symbol: {
            "version": "jump-v1",
            "brackets": [
                {
                    "notional_cap": 50_000.0,
                    "maintenance_rate": 0.004,
                    "cumulative_maintenance_amount": 0.0,
                },
                {
                    "notional_cap": 1_000_000.0,
                    "maintenance_rate": 0.02,
                    "cumulative_maintenance_amount": 0.0,
                },
            ],
        }
        for symbol in ("BTC-USDT-PERP", "ETH-USDT-PERP")
    }


class TestScaledPositionRiskIntegration:
    @pytest.mark.parametrize(
        ("margin_mode", "liquidation_event", "terminal_status"),
        [
            ("isolated", "position_liquidation", "completed"),
            ("cross", "account_liquidation", "account_liquidation"),
        ],
    )
    def test_scale_in_changes_bracket_and_liquidation_outcome(
        self,
        margin_mode: str,
        liquidation_event: str,
        terminal_status: str,
    ) -> None:
        index = pd.date_range("2026-01-01 01:00", periods=2, freq="h", tz="UTC")
        frame = _strict_frame(
            index,
            execution_open=[60_000.0, 60_000.0],
            mark_open=[60_000.0, 60_000.0],
            mark_high=[60_000.0, 60_000.0],
            mark_low=[60_000.0, 60_000.0],
            mark_close=[60_000.0, 60_000.0],
        )
        engine = _strict_engine(
            margin_mode,
            interval="1h",
            position_adjustment="rebalance",
            maintenance_schedules=_bracket_jump_schedules(),
        )

        _execute_strict(
            engine,
            {"BTC-USDT-PERP": frame},
            pd.DataFrame({"BTC-USDT-PERP": [0.4, 0.8]}, index=index),
        )

        event_types = [event["type"] for event in engine.events]
        assert "position_scaled_in" in event_types
        assert liquidation_event in event_types
        assert engine.terminal_status == terminal_status
        assert not engine.positions

    def test_100x_scaling_stress_keeps_account_values_finite(self) -> None:
        index = pd.date_range("2026-01-01 01:00", periods=5, freq="h", tz="UTC")
        btc = _strict_frame(
            index,
            execution_open=[60_000.0, 60_100.0, 59_900.0, 60_200.0, 60_000.0],
            mark_open=[60_000.0] * 5,
            mark_high=[60_100.0] * 5,
            mark_low=[59_900.0] * 5,
            mark_close=[60_000.0] * 5,
        )
        eth = _strict_frame(
            index,
            execution_open=[3_000.0, 2_995.0, 3_005.0, 3_000.0, 3_010.0],
            mark_open=[3_000.0] * 5,
            mark_high=[3_005.0] * 5,
            mark_low=[2_995.0] * 5,
            mark_close=[3_000.0] * 5,
        )
        targets = pd.DataFrame(
            {
                "BTC-USDT-PERP": [0.2, 0.35, 0.1, 0.3, 0.0],
                "ETH-USDT-PERP": [0.2, 0.1, 0.35, 0.1, 0.0],
            },
            index=index,
        )
        engine = _strict_engine(
            "cross",
            interval="1h",
            position_adjustment="rebalance",
            taker_rate=0.0005,
        )

        _execute_strict(
            engine,
            {"BTC-USDT-PERP": btc, "ETH-USDT-PERP": eth},
            targets,
        )

        numeric = [
            engine.capital,
            engine.funding_pnl,
            engine.trading_fees,
            engine.liquidation_fees,
            *[snapshot.equity for snapshot in engine.equity_snapshots],
        ]
        numeric.extend(
            value
            for event in engine.events
            if event["type"] == "risk_snapshot"
            for value in (
                event["margin_balance"],
                event["initial_margin"],
                event["maintenance_margin"],
                event["available_balance"],
            )
        )
        assert all(math.isfinite(value) for value in numeric)
