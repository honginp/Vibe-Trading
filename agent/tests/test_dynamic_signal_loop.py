from __future__ import annotations

import json
import math

import pandas as pd
import pytest

from backtest.engines.base import _normalise_dynamic_targets
from backtest.engines.crypto import CryptoEngine, _strict_json_value


SYMBOL = "BTC-USDT-PERP"
_BRACKETS = (
    '[{"bracket_tier":1,"notional_cap":1000000.0,'
    '"maintenance_rate":0.004,"cumulative_maintenance_amount":0.0}]'
)


def _config(**overrides) -> dict:
    config = {
        "initial_cash": 1_000.0,
        "codes": [SYMBOL],
        "interval": "1h",
        "leverage": 100.0,
        "taker_rate": 0.0,
        "slippage": 0.0,
        "perpetual_strict": True,
        "funding_mode": "data",
        "margin_mode": "cross",
        "liquidation_fee_rate": 0.0,
        "position_adjustment": "rebalance",
        "signal_mode": "dynamic",
        "source": "synthetic",
        "maintenance_schedules": {
            SYMBOL: {
                "version": "test-v1",
                "brackets": [
                    {
                        "notional_cap": 1_000_000.0,
                        "maintenance_rate": 0.004,
                        "cumulative_maintenance_amount": 0.0,
                    }
                ],
            }
        },
    }
    config.update(overrides)
    return config


def _frame(
    index: pd.DatetimeIndex,
    *,
    execution_open: list[float],
    mark_open: list[float],
    mark_high: list[float] | None = None,
    mark_low: list[float] | None = None,
    mark_close: list[float] | None = None,
) -> pd.DataFrame:
    highs = mark_high or mark_open
    lows = mark_low or mark_open
    closes = mark_close or mark_open
    return pd.DataFrame(
        {
            "open": execution_open,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1.0] * len(index),
            "execution_open": execution_open,
            "mark_open": mark_open,
            "mark_high": highs,
            "mark_low": lows,
            "mark_close": closes,
            "funding_rate": [0.0] * len(index),
            "funding_settlement_time": [pd.NaT] * len(index),
            "maintenance_brackets": [_BRACKETS] * len(index),
            "maintenance_bracket_version": ["test-v1"] * len(index),
        },
        index=index,
    )


class Loader:
    name = "synthetic"

    def __init__(self, data_map: dict[str, pd.DataFrame]):
        self.data_map = data_map
        self.calls = 0

    def fetch(self, *_args, **_kwargs):
        self.calls += 1
        return self.data_map


class ExplodingLoader:
    def fetch(self, *_args, **_kwargs):
        raise AssertionError("configuration must fail before data loading")


class StaticSignal:
    def __init__(self, value: float = 0.0):
        self.value = value
        self.generate_calls = 0

    def generate(self, data_map):
        self.generate_calls += 1
        return {
            symbol: pd.Series(self.value, index=frame.index)
            for symbol, frame in data_map.items()
        }


class DynamicSequence:
    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.calls = []

    def generate_dynamic(self, context, account):
        self.calls.append((context, account))
        return self.decisions[len(self.calls) - 1]


def _run(tmp_path, config: dict, frame: pd.DataFrame, strategy):
    loader = Loader({SYMBOL: frame})
    engine = CryptoEngine(config)
    metrics = engine.run_backtest(config, loader, strategy, tmp_path, 252)
    return engine, metrics, loader


@pytest.mark.parametrize(
    ("overrides", "strategy", "required"),
    [
        ({"signal_mode": "future"}, DynamicSequence([{}]), "signal_mode"),
        ({"position_adjustment": "hold"}, DynamicSequence([{}]), "position_adjustment=rebalance"),
        ({"optimizer": "risk_parity"}, DynamicSequence([{}]), "optimizer unset"),
        ({"perpetual_strict": False, "funding_mode": "fixed"}, DynamicSequence([{}]), "CryptoEngine perpetual_strict=true"),
        ({}, object(), "generate_dynamic(context, account)"),
    ],
)
def test_invalid_dynamic_combinations_fail_as_structured_json_before_loading(
    tmp_path, overrides, strategy, required
) -> None:
    config = _config(**overrides)
    engine = CryptoEngine(config)

    with pytest.raises(ValueError) as exc_info:
        engine.run_backtest(config, ExplodingLoader(), strategy, tmp_path)

    error = json.loads(str(exc_info.value))
    assert error["signal_mode"] == config["signal_mode"]
    assert error["required"] == required
    assert error["error"]


@pytest.mark.parametrize(
    "raw",
    [
        [],
        {"UNKNOWN": 0.5},
        {SYMBOL: float("nan")},
        {SYMBOL: float("inf")},
        {SYMBOL: 1.01},
        {SYMBOL: -1.01},
    ],
)
def test_dynamic_target_validation_rejects_invalid_values(raw) -> None:
    with pytest.raises(ValueError):
        _normalise_dynamic_targets(raw, [SYMBOL])


def test_dynamic_targets_fill_missing_symbols_and_normalise_gross_weight() -> None:
    targets = _normalise_dynamic_targets(
        {SYMBOL: 1.0, "ETH-USDT-PERP": -1.0},
        [SYMBOL, "ETH-USDT-PERP", "SOL-USDT-PERP"],
    )

    assert targets == {
        SYMBOL: 0.5,
        "ETH-USDT-PERP": -0.5,
        "SOL-USDT-PERP": 0.0,
    }


def test_dynamic_audit_maps_non_finite_values_to_json_null() -> None:
    safe = _strict_json_value(
        {"nan": float("nan"), "positive_inf": float("inf"), "ok": 1.0}
    )

    assert safe == {"nan": None, "positive_inf": None, "ok": 1.0}
    assert json.loads(json.dumps(safe, allow_nan=False))["nan"] is None


def test_precomputed_mode_remains_on_generate_path_without_dynamic_artifacts(
    tmp_path,
) -> None:
    index = pd.date_range("2026-01-01 01:00", periods=2, freq="h", tz="UTC")
    frame = _frame(index, execution_open=[100.0, 100.0], mark_open=[100.0, 100.0])

    for suffix, mode in (("omitted", None), ("explicit", "precomputed")):
        config = _config(position_adjustment="hold")
        if mode is None:
            config.pop("signal_mode")
        else:
            config["signal_mode"] = mode
        signal = StaticSignal()
        run_dir = tmp_path / suffix
        engine, _, _ = _run(run_dir, config, frame, signal)

        assert signal.generate_calls == 1
        assert not (run_dir / "artifacts" / "account_snapshots.jsonl").exists()
        summary = json.loads(
            (run_dir / "artifacts" / "perpetual_summary.json").read_text("utf-8")
        )
        assert "dynamic_signal_mode" not in summary["fidelity_flags"]


def test_callback_sees_mark_open_equity_and_equity_tp_closes_first_eligible_bar(
    tmp_path,
) -> None:
    index = pd.date_range("2026-01-01 01:00", periods=3, freq="h", tz="UTC")
    frame = _frame(
        index,
        execution_open=[100.0, 110.0, 110.0],
        mark_open=[100.0, 110.0, 110.0],
    )

    class EquityTp:
        def __init__(self):
            self.calls = []
            self.opened = False

        def generate_dynamic(self, context, account):
            self.calls.append((context, account))
            if not self.opened:
                self.opened = True
                return {SYMBOL: 0.5}
            if account.equity >= account.initial_capital * 1.2:
                return {}
            return {SYMBOL: 0.5}

    strategy = EquityTp()
    engine, metrics, loader = _run(tmp_path, _config(leverage=20.0), frame, strategy)

    assert loader.calls == 1
    assert len(strategy.calls) == 3
    assert strategy.calls[1][0].mark_open == ((SYMBOL, 110.0),)
    assert strategy.calls[1][1].total_unrealized_pnl == pytest.approx(1_000.0)
    assert engine.trades[0].exit_time == index[1]
    assert metrics["perpetual_fidelity_flags"] == ["dynamic_signal_mode"]
    rows = [
        json.loads(line)
        for line in (tmp_path / "artifacts" / "account_snapshots.jsonl")
        .read_text("utf-8")
        .splitlines()
    ]
    assert len(rows) == 3
    assert rows[1]["account_snapshot"]["total_unrealized_pnl"] == pytest.approx(1_000.0)
    assert all(math.isfinite(row["target_weights"][SYMBOL]) for row in rows)


def test_terminal_cross_liquidation_prevents_callback(tmp_path) -> None:
    index = pd.date_range("2026-01-01 01:00", periods=3, freq="h", tz="UTC")
    frame = _frame(
        index,
        execution_open=[100.0, 99.0, 99.0],
        mark_open=[100.0, 99.0, 99.0],
    )
    strategy = DynamicSequence([{SYMBOL: 1.0}])

    engine, _, _ = _run(tmp_path, _config(), frame, strategy)

    assert len(strategy.calls) == 1
    assert engine.terminal_status == "account_liquidation"


def test_isolated_liquidation_view_is_flat_and_same_bar_reentry_is_blocked(tmp_path) -> None:
    index = pd.date_range("2026-01-01 01:00", periods=2, freq="h", tz="UTC")
    frame = _frame(
        index,
        execution_open=[100.0, 99.0],
        mark_open=[100.0, 99.0],
    )
    strategy = DynamicSequence([{SYMBOL: 1.0}, {SYMBOL: 1.0}])

    engine, _, _ = _run(tmp_path, _config(margin_mode="isolated"), frame, strategy)

    assert len(strategy.calls) == 2
    assert strategy.calls[1][1].positions == ()
    assert len(
        [
            event
            for event in engine._perpetual_events
            if event["event_type"] == "market_fill" and event["action"] == "open"
        ]
    ) == 1


class Cascade:
    def __init__(self, margin_floor: float | None):
        self.margin_floor = margin_floor
        self.calls = 0

    def generate_dynamic(self, context, account):
        self.calls += 1
        if not account.positions:
            return {SYMBOL: 0.2}
        position = account.positions[0]
        if self.margin_floor is not None and position.margin_ratio < self.margin_floor:
            mark = dict(context.mark_open)[SYMBOL]
            held_weight = abs(position.signed_quantity) * mark / (
                account.equity * position.leverage
            )
            return {SYMBOL: held_weight}
        return {SYMBOL: 0.95}


def test_100x_margin_floor_cascade_survives_when_uncapped_liquidates(tmp_path) -> None:
    index = pd.date_range("2026-01-01 01:00", periods=2, freq="h", tz="UTC")
    frame = _frame(
        index,
        execution_open=[100.0, 101.0],
        mark_open=[100.0, 100.1],
        mark_high=[100.0, 100.1],
        mark_low=[100.0, 99.5],
        mark_close=[100.0, 100.0],
    )

    capped, _, _ = _run(
        tmp_path / "capped",
        _config(margin_mode="isolated"),
        frame,
        Cascade(margin_floor=3.0),
    )
    uncapped, _, _ = _run(
        tmp_path / "uncapped",
        _config(margin_mode="isolated"),
        frame,
        Cascade(margin_floor=None),
    )

    assert not any(
        event["event_type"] == "position_liquidation"
        for event in capped._perpetual_events
    )
    assert any(
        event["event_type"] == "position_liquidation"
        for event in uncapped._perpetual_events
    )
