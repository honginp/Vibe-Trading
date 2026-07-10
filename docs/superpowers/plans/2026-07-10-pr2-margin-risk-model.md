# PR 2 Isolated and Cross Margin Risk Model Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a pure deterministic risk model for isolated positions and single-asset USDT cross-margin accounts, then integrate terminal liquidation semantics into historical crypto backtests.

**Architecture:** A focused `perpetual_risk.py` module owns immutable state contracts and pure calculations. `CryptoEngine` adapts its historical positions and frames to the model. Cross account liquidation closes all positions and terminates the run; isolated liquidation closes only breached positions.

**Tech Stack:** Python 3.12 dataclasses, pandas, pytest.

## Global Constraints

- No live account snapshot or Binance API access.
- No open-order margin, hedge mode, COIN-M, non-USDT collateral, partial liquidation, ADL, or insurance-fund replay.
- Mark prices trigger risk; normal market fills use `execution_open`.
- Entry and exit use `taker_rate`; funding, trading, and liquidation fees remain separate.
- Strict 100x rejects intervals above one hour.

---

### Task 1: Pure state and bracket contracts

**Files:**
- Create: `agent/backtest/perpetual_risk.py`
- Test: `agent/tests/test_perpetual_risk.py`

**Interfaces:**
- `MaintenanceBracket(notional_cap, maintenance_rate, cumulative_maintenance_amount)`
- `MaintenanceSchedule(symbol, version, config_hash, brackets)`
- `PositionState(symbol, quantity, entry_price, leverage, accumulated_entry_fee, isolated_margin)`
- `AccountState(wallet_balance, positions, margin_mode, terminal_status)`
- `ExecutionFrame(timestamp, execution_open)`
- `MarketRiskFrame(timestamp, mark_open, mark_high, mark_low, mark_close, funding_rate, funding_settlement_time, schedule, source, fidelity_flags)`

- [ ] Write validation tests for signed quantities, sorted caps, non-negative rates/amounts, supported margin modes, terminal state, frame timestamps, and stable config hashes.
- [ ] Confirm import/constructor tests fail.
- [ ] Implement frozen dataclasses and validation with standard library only.
- [ ] Run focused tests and commit with DCO.

### Task 2: Maintenance and isolated liquidation

**Files:**
- Modify: `agent/backtest/perpetual_risk.py`
- Test: `agent/tests/test_perpetual_risk.py`

**Interfaces:**
- `maintenance_margin(position, mark_price, schedule) -> float`
- `evaluate_isolated(account, frames) -> RiskSnapshot`

- [ ] Write formula and bracket-boundary tests for `abs(notional) * rate - cumulative_amount`.
- [ ] Write tests proving only the breached isolated position is selected and other positions survive.
- [ ] Confirm failures, implement minimal pure calculations, and rerun.
- [ ] Commit with DCO: `git commit -s -m "feat(backtest): model isolated perpetual liquidation"`.

### Task 3: Cross account risk and terminal liquidation

**Files:**
- Modify: `agent/backtest/perpetual_risk.py`
- Test: `agent/tests/test_perpetual_risk.py`

**Interfaces:**
- `CrossMarginRiskModel.evaluate(account, frames, price_field) -> RiskSnapshot`
- Snapshot fields include margin balance, initial margin, maintenance margin, available balance, per-position contributions, status, liquidation targets, and fidelity flags.

- [ ] Write multi-symbol tests proving profitable P&L supports losing positions, maintenance is summed, and liquidation occurs at `margin_balance <= maintenance_margin`.
- [ ] Write terminal tests proving every cross position becomes a liquidation target.
- [ ] Write conservative-extrema tests asserting `conservative_intrabar_assumption`.
- [ ] Confirm failures, implement pure account-level math, and rerun.
- [ ] Commit with DCO: `git commit -s -m "feat(backtest): add cross-margin account risk model"`.

### Task 4: Historical engine event order

**Files:**
- Modify: `agent/backtest/engines/base.py`
- Modify: `agent/backtest/engines/crypto.py`
- Modify: `agent/backtest/models.py`
- Test: `agent/tests/test_crypto_engine.py`

- [ ] Write tests for frame validation, funding-before-fill eligibility, pre-execution `mark_open` checks, post-execution adverse checks, isolated continuation, and cross termination.
- [ ] Confirm failures against the current `on_bar`-before-rebalance loop.
- [ ] Introduce the smallest crypto-specific event-order hook without changing other market engines.
- [ ] Persist separate trading/funding/liquidation fees and terminal status.
- [ ] Run risk, crypto, base-engine, and composite-engine regression tests.
- [ ] Commit with DCO: `git commit -s -m "feat(backtest): enforce perpetual risk event order"`.

### Task 5: Strict fidelity and artifacts

**Files:**
- Modify: `agent/backtest/engines/crypto.py`
- Modify: `agent/backtest/engines/base.py`
- Test: `agent/tests/test_crypto_engine.py`

- [ ] Write tests rejecting missing mark/funding/bracket data, unsynchronized symbols, daily strict 100x, and intervals above one hour.
- [ ] Add risk events and summary artifacts with version/hash and fidelity flags.
- [ ] Run focused tests, `git diff --check`, and ruff.
- [ ] Commit with DCO: `git commit -s -m "feat(backtest): persist perpetual fidelity evidence"`.
