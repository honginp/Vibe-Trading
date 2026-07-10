# PR 1 Draft — Binance USD-M historical data contract

## Summary

- Add an explicit `*-USDT-PERP` symbol contract for Binance USD-M history.
- Fetch normal trade OHLCV, mark-price OHLCV, and funding settlements separately.
- Fail closed when required perpetual history is missing or unsynchronized.

## Why

The existing crypto loader treats symbols as spot by default, while a
perpetual backtest needs exchange-grounded mark prices and settlement funding.
This is the data-only slice proposed in #462; it does not change order
execution or add a live connector.

## Changes

- Map `BTC-USDT-PERP` to CCXT `BTC/USDT:USDT` on `binanceusdm`.
- Keep `execution_open` separate from `mark_open`, `mark_high`, `mark_low`, and
  `mark_close`.
- Add bounded historical funding pagination and aligned `funding_rate` /
  `funding_settlement_time` fields.
- Keep spot symbols and cache identities backward-compatible; spot and
  perpetual cache keys cannot collide.
- Document the historical-only, no-fallback contract.

## Test Plan

- [x] `pytest agent/tests/test_ccxt_perpetual_loader.py agent/tests/test_ccxt_loader_bounded.py agent/tests/test_ccxt_loader_proxy.py -q` — 22 passed.
- [x] `ruff check agent/backtest/loaders/ccxt_loader.py agent/tests/test_ccxt_perpetual_loader.py`.
- [x] `git diff --check upstream/main...HEAD`.
- [ ] Full suite on this isolated branch. The combined personal stack ran
  5,051 passing tests; its remaining 1 failure and 9 errors reproduce on clean
  `upstream/main` and are Windows chmod/symlink limitations.

## Safety and network risk

- Runtime access is public, read-only CCXT market data; no API key is accepted
  or required by this path.
- Tests use fake exchanges and make no network requests.
- No broker, OAuth, wallet, order, deployment, or credential surface changes.

## Fidelity notes

- This PR supplies historical inputs only; it does not claim liquidation-engine
  fidelity.
- Funding settlements are explicit. There is no fallback to fixed funding or
  spot close.
- Missing, duplicate, partial, or timestamp-misaligned settlement history is an
  error.

## Out of scope

Backtest accounting, isolated/cross liquidation, position scaling, open orders,
paper trading, live account reads, and live execution.

## Rollback

Revert the four commits in this branch. Existing spot symbols retain their old
path, so disabling `*-PERP` usage is also an immediate operational rollback.
