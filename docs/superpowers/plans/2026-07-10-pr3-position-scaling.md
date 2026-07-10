# PR 3 Position Scaling and De-scaling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add opt-in same-direction target resizing with correct margin, weighted entry, proportional realized P&L, and fee accounting.

**Architecture:** Preserve current behavior as `position_adjustment="hold"`. The opt-in `rebalance` path adjusts only the delta quantity, reuses market-specific size/margin/P&L methods, and emits explicit scale events. It integrates with the perpetual risk model after each fill.

**Tech Stack:** Python 3.12, pandas, numpy, pytest.

## Global Constraints

- Existing backtests remain byte/behavior compatible in default `hold` mode.
- All entry, exit, scale-in, and scale-out fills use `taker_rate` for PRs 1-3.
- No resting orders, maker fills, martingale-specific engine class, or automatic recovery after cross liquidation.

---

### Task 1: Opt-in adjustment contract

**Files:**
- Modify: `agent/backtest/engines/base.py`
- Test: `agent/tests/test_base_engine.py`

- [ ] Write tests proving default `hold` ignores same-direction weight changes and `rebalance` requests a delta adjustment.
- [ ] Confirm the new opt-in test fails while legacy behavior remains green.
- [ ] Add validated `position_adjustment` config with only `hold` and `rebalance`.
- [ ] Run base-engine regressions and commit with DCO.

### Task 2: Scale-in accounting

**Files:**
- Modify: `agent/backtest/engines/base.py`
- Modify: `agent/backtest/models.py`
- Test: `agent/tests/test_base_engine.py`
- Test: `agent/tests/test_crypto_engine.py`

- [ ] Write tests for weighted-average entry, delta margin, taker fee, accumulated entry fee, capital cap, and rounded delta size.
- [ ] Confirm failures against the no-resize implementation.
- [ ] Implement minimal scale-in using a replacement immutable `Position`.
- [ ] Emit `position_scaled_in` with before/after quantity and fee attribution.
- [ ] Run tests and commit with DCO.

### Task 3: Scale-out and partial realized P&L

**Files:**
- Modify: `agent/backtest/engines/base.py`
- Modify: `agent/backtest/models.py`
- Test: `agent/tests/test_base_engine.py`
- Test: `agent/tests/test_crypto_engine.py`

- [ ] Write tests for proportional margin release, realized P&L, taker fee, remaining entry fee, full-close boundary, and reversal.
- [ ] Confirm failures, implement the delta close, and emit `position_scaled_out`.
- [ ] Ensure full close still produces one completed trade and no zero-sized position.
- [ ] Run tests and commit with DCO.

### Task 4: Perpetual risk integration and stress evidence

**Files:**
- Modify: `agent/backtest/engines/crypto.py`
- Test: `agent/tests/test_crypto_engine.py`
- Test: `agent/tests/test_perpetual_risk.py`

- [ ] Write isolated and cross tests where scaling changes maintenance margin and liquidation outcome.
- [ ] Add 100x stress tests asserting finite wallet, margin, fees, and terminal snapshots.
- [ ] Confirm failures, wire risk evaluation after every delta fill, and rerun.
- [ ] Run all relevant tests, `git diff --check`, and ruff.
- [ ] Commit with DCO: `git commit -s -m "feat(backtest): integrate scaled positions with margin risk"`.

### Task 5: Personal branch and PR slice preparation

- [ ] Merge current `main` into `codex/perps-personal`; resolve only on the personal branch.
- [ ] Push `codex/perps-personal` to `origin` so rejected work remains durable.
- [ ] Cut each upstream PR branch from current `upstream/main` and cherry-pick only that PR's signed commits.
- [ ] Verify each PR branch independently with its targeted tests and DCO trailers.
- [ ] Do not merge any PR branch or `codex/perps-personal` into local `main`.
