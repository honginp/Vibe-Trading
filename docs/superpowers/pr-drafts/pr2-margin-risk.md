# PR 2 Draft — Isolated and cross USD-M margin risk

## Stack note

Prepared on top of PR 1. Do not open until maintainers approve the direction and
PR 1 is accepted; then refresh the branch from current `upstream/main` so the PR
diff contains only this slice.

## Summary

- Add immutable perpetual account, position, execution, mark-risk, and
  maintenance-bracket contracts.
- Model isolated liquidation per position and single-asset USDT cross
  liquidation at account level.
- Enforce funding-before-fill and pre/post-execution risk order with explicit
  terminal semantics and fidelity artifacts.

## Why

The legacy crypto engine uses fixed funding, close-price liquidation, and a
simplified OKX-like maintenance table. That is not sufficient for realistic
Binance USD-M historical research. Related planning: #462.

## Changes

- Cross accounting uses:
  - `margin_balance = wallet_balance + total_unrealized_pnl`;
  - `initial_margin = sum(position_initial_margin)`;
  - `maintenance_margin = sum(maintenance_margin_per_position)`;
  - `available_balance = margin_balance - initial_margin`.
- Cross liquidation at `margin_balance <= maintenance_margin` closes every
  position, emits `account_liquidation`, and permanently terminates the run.
- Isolated liquidation closes only breached positions, emits
  `position_liquidation`, and lets other positions continue.
- Maintenance uses versioned, hashed per-symbol brackets and
  `abs(notional) * maintenance_rate - cumulative_maintenance_amount`.
- Normal market fills use `execution_open`; risk uses mark OHLC and adverse
  `mark_low` for longs / `mark_high` for shorts.
- Entry and exit are taker fills. Trading, funding, and liquidation fees are
  persisted separately.
- Strict 100x rejects intervals above one hour; one hour is documented as a
  resolution ceiling, not sequence precision.

## Test Plan

- [x] Focused loader/risk/crypto/base regression command — 100 passed.
- [x] Ruff on the changed engine, risk-model, and test files.
- [x] `git diff --check codex/binance-usdm-data...HEAD`.
- [ ] Full suite on this isolated stack branch. The combined personal branch
  ran 5,051 passing tests; the remaining Windows-only failures reproduce on
  clean `upstream/main`.

## Safety and network risk

- Pure historical backtest and synthetic test fixtures; no network in tests.
- No Binance account API, API key, broker writes, OAuth, paper orders, or live
  execution.
- Cross account liquidation is fail-closed and terminal by design.

## Fidelity notes

This is a conservative historical simulation, not an identical reproduction of
Binance's liquidation engine. Multi-symbol same-bar adverse extrema emit
`conservative_intrabar_assumption` because their millisecond sequence is
unknown. Artifacts persist bracket version/hash and all fidelity flags.

## Out of scope

Open-order margin, limit/maker fills, hedge mode, COIN-M, non-USDT collateral,
multi-assets or portfolio margin, partial liquidation, ADL, insurance-fund
replay, order-book replay, Shadow Account live reconciliation, paper trading,
and live execution.

## Rollback

Revert this slice or leave `perpetual_strict` disabled. The legacy path remains
available for existing configurations.
