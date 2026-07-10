# PR 3 Draft — Opt-in position scaling and de-scaling

## Stack note

Prepared on top of PR 2. Do not open until the data and risk slices are accepted;
then refresh from current `upstream/main` so the review diff contains only this
slice.

## Summary

- Add opt-in same-direction target resizing with default `hold` compatibility.
- Account for scale-in weighted entry, delta margin, and taker fees.
- Account for partial reductions, proportional realized P&L, released margin,
  and remaining entry-fee attribution.

## Why

The current engine ignores same-direction target-weight changes, so cascade and
de-cascade strategies cannot be represented honestly. This adds generic target
rebalancing without placing martingale logic in the engine.

## Changes

- Validate `position_adjustment` as `hold` (default) or `rebalance`.
- Scale in only the delta quantity and calculate a weighted-average entry.
- Scale out only the delta quantity, emit a partial trade record, release margin,
  realize proportional P&L, and retain entry commission pro rata.
- Preserve full close and reversal semantics; never retain zero-sized positions.
- Emit `position_scaled_in` / `position_scaled_out` events and feed each updated
  position into isolated/cross post-fill risk evaluation.
- Add bracket-jump liquidation tests and finite-value stress evidence at 100x.

## Test Plan

- [x] Focused loader/risk/crypto/base regression command — 111 passed.
- [x] Ruff on changed engine, risk-model, and test files.
- [x] `git diff --check codex/perp-engine-fidelity...HEAD`.
- [ ] Full suite on this isolated stack branch. The combined personal branch
  ran 5,051 passing tests; the remaining Windows-only failures reproduce on
  clean `upstream/main`.

## Safety and network risk

- Pure deterministic historical accounting; all tests are synthetic and
  offline.
- No open orders, broker writes, API keys, OAuth, paper trading, or live
  execution.
- Insufficient capital reduces the requested delta and never permits negative
  non-finite size/margin values.

## Fidelity notes

Scaling changes notional and therefore maintenance-bracket selection, but the
same conservative intrabar assumptions from PR 2 still apply. The engine does
not infer martingale steps; strategies continue to emit target weights in
`[-1, 1]`.

## Out of scope

Resting orders, maker fills, order-book queueing, recovery after terminal cross
liquidation, and any live or paper execution.

## Rollback

Leave `position_adjustment` at its default `hold`, or revert this slice. Existing
same-direction behavior remains unchanged in `hold` mode.
