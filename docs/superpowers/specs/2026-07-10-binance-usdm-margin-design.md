# Binance USD-M Historical Margin Design

## Purpose

Add reproducible Binance USD-M perpetual research to Vibe-Trading without live
API access, credentials, paper trading, or broker writes. The historical model
supports both isolated and single-asset USDT cross margin, distinguishes
execution prices from mark prices, and stops a cross-margin run after terminal
account liquidation.

## Contribution and branch boundaries

- `main` follows `upstream/main` only.
- `codex/perps-personal` is the durable personal integration branch.
- Upstream updates are fast-forwarded on `main`, then merged from `main` into
  `codex/perps-personal`.
- Personal feature commits are never merged into `main` unless explicitly
  selected as a local baseline.
- Upstream contributions are cut as three reviewable PR branches from
  `upstream/main`; rejected PR commits remain reachable from
  `codex/perps-personal` and `origin`.

## Scope

PRs 1-3 are pure historical backtests for Binance USD-M linear `*/USDT`
perpetuals in one-way position mode. They model market fills only. Open orders,
maker fills, hedge mode, COIN-M, non-USDT collateral, multi-assets mode,
portfolio margin, partial liquidation, ADL, insurance-fund sequencing,
order-book replay, Shadow Account reconciliation, and live execution are out of
scope.

## State contracts

`AccountState` owns realized `wallet_balance`, open positions, margin mode, and
terminal status. `PositionState` owns signed quantity, entry price, leverage,
accumulated entry fee, and isolated margin when applicable; it never stores a
mark price. `ExecutionFrame` owns `execution_open` for normal market fills.
`MarketRiskFrame` owns synchronized mark OHLC, funding rate and settlement
timestamp, maintenance brackets, source metadata, and fidelity flags.

Maintenance brackets are per-symbol, versioned, and hashed. Each bracket has
`notional_cap`, `maintenance_rate`, and
`cumulative_maintenance_amount`. Maintenance margin is:

```text
abs(notional) * maintenance_rate - cumulative_maintenance_amount
```

## Per-bar event order

1. Validate execution and risk frames, synchronized timestamps, funding
   settlements, and bracket metadata.
2. Apply funding only to positions opened before the settlement timestamp.
3. Run a pre-execution risk check at `mark_open` for carried positions.
4. Execute target-position changes at `execution_open`; all strategy fills use
   `taker_rate`.
5. Compute post-execution risk using mark prices and adverse intrabar extremes:
   `mark_low` for longs and `mark_high` for shorts.
6. Apply isolated or cross liquidation semantics.
7. Persist risk/events snapshots; continue after isolated liquidation or stop
   permanently after cross account liquidation.

Funding, trading fees, and liquidation fees are separate ledger events.
Liquidation triggers use mark prices. Forced-close fills use an explicit,
documented liquidation-fill assumption and are never confused with normal
`execution_open` fills.

## Margin semantics

Isolated liquidation is position-local:

```text
position_margin_balance = isolated_margin + position_unrealized_pnl
liquidate when position_margin_balance <= position_maintenance_margin
```

Only the breached position closes and emits `position_liquidation`; other
positions and the run continue.

Cross margin is a single-asset USDT account model with no open-order margin:

```text
margin_balance = wallet_balance + total_unrealized_pnl
initial_margin = sum(position_initial_margin)
maintenance_margin = sum(maintenance_margin_per_position)
available_balance = margin_balance - initial_margin
liquidate when margin_balance <= maintenance_margin
```

Cross liquidation closes every position, applies liquidation fees, emits
`account_liquidation`, marks the account terminal, writes the final snapshot,
and emits `run_terminated`. The run cannot recover or reopen positions.

## Strict fidelity rules

Strict perpetual runs require complete mark-price OHLC, explicit funding rates
and settlement timestamps, synchronized timestamps for every symbol, separate
execution and mark prices, and versioned bracket configuration. They never
silently fall back to spot close, fixed funding, or unsynchronized forward
fills.

For strict 100x runs, one hour is the maximum accepted interval and daily bars
are rejected. One hour is only a resolution ceiling, not a guarantee of exact
liquidation sequencing. Combining adverse extrema across symbols emits
`conservative_intrabar_assumption` because those extrema may not occur at the
same millisecond.

## Events and artifacts

The engine can emit `frame_validated`, `frame_validation_failed`,
`funding_payment`, `market_fill`, `position_scaled_in`,
`position_scaled_out`, `position_closed`, `trading_fee`, `liquidation_fee`,
`position_liquidation`, `account_liquidation`, `risk_snapshot`,
`fidelity_warning`, and `run_terminated`.

Run artifacts record data source, interval, bracket version/hash, fee rates,
funding totals, trading fees, liquidation fees, liquidation counts, margin mode,
terminal status, and fidelity flags.

## Explicit simplifications

This is a conservative, reproducible backtest rather than an exact replay of
Binance's liquidation engine. It closes all cross positions at the modeled
account threshold; it does not reproduce partial liquidation, ADL,
insurance-fund behavior, queue priority, or order-book fills. Historical
accuracy of maintenance brackets depends on the supplied versioned bracket
configuration. Intrabar adverse extrema can liquidate earlier than the actual
exchange path.

## Deferred phase

A later Shadow Account phase may add a read-only `BinanceAccountSnapshot` that
reads live account figures and produces drift reports against the pure risk
model. It may not mutate model state or place/cancel orders. Live execution is
not part of the current perpetual roadmap.
