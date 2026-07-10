# PR 1 Binance USD-M Data Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an explicit, read-only historical Binance USD-M data contract with separate execution and mark prices plus historical funding settlements.

**Architecture:** Extend the existing CCXT loader only for symbols ending in `-PERP`. Spot symbols keep their current path. Perpetual symbols use Binance USD-M canonical symbols, fetch trade-price and mark-price candles separately, align explicit funding settlements, and use distinct cache identities.

**Tech Stack:** Python 3.12, pandas, CCXT, pytest.

## Global Constraints

- No credentials, live API account reads, broker writes, paper trading, or execution connectors.
- Public symbol: `BTC-USDT-PERP`; canonical CCXT symbol: `BTC/USDT:USDT`.
- Normal OHLC remains available for signal compatibility; `execution_open` and mark OHLC are explicit risk fields.
- Strict mode never falls back to spot close or fixed funding.
- All CI tests are network-free.

---

### Task 1: Explicit perpetual symbol and cache contract

**Files:**
- Modify: `agent/backtest/loaders/ccxt_loader.py`
- Modify: `agent/backtest/loaders/base.py`
- Test: `agent/tests/test_ccxt_perpetual_loader.py`

**Interfaces:**
- Produces `_parse_ccxt_symbol(code: str) -> tuple[str, str]`, returning canonical symbol and instrument type.
- Produces cache identities that distinguish `BTC-USDT` from `BTC-USDT-PERP`.

- [ ] Write tests proving spot maps to `BTC/USDT`, perpetual maps to `BTC/USDT:USDT`, malformed `-PERP` symbols fail, and cache keys differ.
- [ ] Run the focused tests and confirm failure because the parser/contract is absent.
- [ ] Implement the smallest parser and cache-key change; do not change existing spot fetch behavior.
- [ ] Run focused loader and existing cache tests.
- [ ] Commit with DCO: `git commit -s -m "feat(data): add explicit Binance USD-M symbol contract"`.

### Task 2: Separate execution and mark candles

**Files:**
- Modify: `agent/backtest/loaders/ccxt_loader.py`
- Test: `agent/tests/test_ccxt_perpetual_loader.py`

**Interfaces:**
- Perpetual frames add `execution_open`, `mark_open`, `mark_high`, `mark_low`, and `mark_close`.
- Existing `open/high/low/close/volume` columns remain trade-price data for signal compatibility.

- [ ] Add fake-exchange tests that assert separate calls for trade OHLCV and mark OHLCV and exact timestamp alignment.
- [ ] Confirm tests fail because mark data is not fetched.
- [ ] Implement mark OHLCV fetching through the existing bounded pagination/retry path with explicit CCXT mark-price params.
- [ ] Reject missing or duplicate mark timestamps in strict perpetual frames.
- [ ] Run focused and existing CCXT bounded/proxy tests.
- [ ] Commit with DCO: `git commit -s -m "feat(data): separate USD-M execution and mark prices"`.

### Task 3: Historical funding settlement alignment

**Files:**
- Modify: `agent/backtest/loaders/ccxt_loader.py`
- Test: `agent/tests/test_ccxt_perpetual_loader.py`

**Interfaces:**
- Perpetual frames add `funding_rate` and `funding_settlement_time`.
- Non-settlement rows carry an explicit zero rate and null settlement timestamp; settlement rows carry the exchange value and timestamp.

- [ ] Add fake funding-history tests for pagination, positive/negative/zero rates, duplicate settlements, partial history, and alignment to one-hour bars.
- [ ] Confirm failures because historical funding is absent.
- [ ] Implement bounded `fetch_funding_rate_history` pagination using the same request deadline as OHLCV.
- [ ] Fail strict fetches on missing settlements inside the requested covered period; never substitute the fixed engine rate.
- [ ] Run loader tests, `git diff --check`, and ruff on changed files.
- [ ] Commit with DCO: `git commit -s -m "feat(data): align historical USD-M funding settlements"`.

### Task 4: User-facing contract and PR evidence

**Files:**
- Modify: `agent/SKILL.md`
- Modify: `README.md`
- Test: `agent/tests/test_ccxt_perpetual_loader.py`

- [ ] Document `-PERP`, execution/mark separation, funding fields, strict failure behavior, and historical-only scope.
- [ ] Run targeted tests and the repository's general safe checks that are available locally.
- [ ] Record any unavailable full-suite dependencies in the PR body instead of claiming they passed.
- [ ] Commit with DCO: `git commit -s -m "docs(data): document Binance USD-M historical frames"`.
