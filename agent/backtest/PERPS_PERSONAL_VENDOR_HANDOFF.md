# Perps Personal Vendor Handoff

**Goal:** Keep `perps-personal` as a durable personal vendor branch for the USD-M perpetual roadmap while upstreamable work continues through small PRs against `HKUDS/Vibe-Trading:main`.

**Architecture:** `perps-personal` is an integration branch, not a PR branch. Upstream contributions start from fresh `upstream/main` worktrees, land as small reviewed PRs, then are vendored back into `perps-personal` together with any remaining personal-only functionality. This keeps the personal branch ahead for research while preventing private roadmap state from leaking into upstream PRs.

**Scope:** Historical backtest, shadow reconciliation, and research evidence. Live execution and broker-write paths are outside this handoff.

## Global Constraints

- Do not treat `perps-personal` as an upstream PR head.
- Do not touch live execution, broker write paths, API keys, OAuth, or credential tests from this branch unless a separate explicit live-execution roadmap is opened.
- Keep upstream PRs fixture-only or read-only when the issue scope says so.
- Use DCO commits for upstream-bound work: `git commit -s`.
- Do not add AI attribution trailers or AI assistant names to commits or PR bodies.
- Do not silently vendor roadmap/private docs into upstream contribution branches.
- Preserve dirty work; if a worktree is not clean, stop and checkpoint before sync.
- `perps-personal` may carry personal-only integration commits, but every upstream slice must be reproducible from `upstream/main`.

## Current Branch State

As of 2026-08-28, local inspection shows:

- Worktree: `C:\Gitlab\Vibe-Trading-perps-personal`
- Branch: `codex/perps-personal-upstream-20260802`
- Worktree status: clean before this handoff document
- Divergence vs `upstream/main`: `15` commits ahead, `642` commits behind
- Latest upstream fetched: `80ffdda4 docs(readme): add 2026-08-27 news entry across all six READMEs`

Personal-only capabilities currently visible in the branch diff against upstream:

- `agent/backtest/dynamic_signals.py`
- dynamic signal snapshots and callback loop
- strict dynamic audit JSON coverage
- atomic USD-M position rebalancing
- strict position rebalancing in the crypto engine
- tests around `base.py`, `crypto.py`, dynamic signal loop, and dynamic signal snapshots

Upstream capabilities that must be re-vendored into this branch:

- Shadow 1 reconciliation contracts from PR #1106
- Shadow 2 read-only USD-M account snapshot path from PR #1229
- Shadow 3 drift evidence artifacts from PR #1230
- recent live safety fixes around flatten latch/error envelopes from PRs #1232 and #1233
- market source priority changes from PR #1231

## Operating Model

Use two lanes.

Lane A is upstream contribution:

- Start from `upstream/main`.
- Create a fresh worktree and branch named `codex/<small-slice>`.
- Implement one reviewable slice.
- Run focused tests plus `ruff` and `git diff --check`.
- Open PR to `HKUDS/Vibe-Trading:main`.
- After merge, fetch upstream and record the merge commit or PR number in this handoff or a follow-up note.

Lane B is personal vendoring:

- Work only in `C:\Gitlab\Vibe-Trading-perps-personal`.
- Merge current `upstream/main` into `codex/perps-personal-upstream-20260802`.
- Resolve conflicts by preserving upstream behavior as default and keeping personal-only features opt-in.
- Run the perps-focused test set.
- Commit the vendor merge and any conflict-resolution patches locally.
- Push only to the personal fork branch, not upstream.

## Task 1: Refresh Perps Personal From Upstream

1. Verify the worktree is clean:

```bash
git -C C:\Gitlab\Vibe-Trading-perps-personal status --short
```

Expected: no output.

2. Fetch upstream:

```bash
git -C C:\Gitlab\Vibe-Trading-perps-personal fetch upstream --prune
```

Expected: `upstream/main` updates without authentication errors.

3. Record divergence before merging:

```bash
git -C C:\Gitlab\Vibe-Trading-perps-personal rev-list --left-right --count HEAD...upstream/main
git -C C:\Gitlab\Vibe-Trading-perps-personal log --oneline HEAD --not upstream/main
git -C C:\Gitlab\Vibe-Trading-perps-personal log --oneline upstream/main --not HEAD -20
```

Expected: local-only perps commits are visible; recent upstream PRs are visible.

4. Merge upstream into the personal branch:

```bash
git -C C:\Gitlab\Vibe-Trading-perps-personal merge upstream/main
```

Expected: merge either succeeds cleanly or reports conflicts.

5. Resolve conflicts with this priority order:

- Upstream defaults win for existing public behavior.
- Personal perps behavior stays opt-in.
- Shadow Account artifacts stay read-only and evidence-only.
- Dynamic strategy callbacks must not receive full future data from engine-provided state.
- Position rebalancing must not become live execution.
- If a conflict touches `agent/backtest/engines/base.py` or `agent/backtest/engines/crypto.py`, read both sides before choosing.

6. Run focused validation:

```bash
pytest agent/tests/test_base_engine.py agent/tests/test_crypto_engine.py agent/tests/test_dynamic_signals.py agent/tests/test_dynamic_signal_loop.py agent/tests/test_perpetual_risk.py
ruff check agent/backtest/dynamic_signals.py agent/backtest/engines/base.py agent/backtest/engines/crypto.py agent/backtest/perpetual_risk.py agent/tests/test_base_engine.py agent/tests/test_crypto_engine.py agent/tests/test_dynamic_signals.py agent/tests/test_dynamic_signal_loop.py agent/tests/test_perpetual_risk.py
git diff --check
```

Expected: all focused tests pass; Ruff passes; diff check passes.

7. Commit the vendor update:

```bash
git -C C:\Gitlab\Vibe-Trading-perps-personal add -A
git -C C:\Gitlab\Vibe-Trading-perps-personal commit -s -m "chore(perps-personal): vendor upstream main"
```

Expected: one signed vendor commit or merge commit that preserves both upstream and personal perps history.

## Task 2: Keep Personal Advantage After Vendoring

1. Reconfirm personal-only feature surface:

```bash
git -C C:\Gitlab\Vibe-Trading-perps-personal diff --stat upstream/main...HEAD
git -C C:\Gitlab\Vibe-Trading-perps-personal diff --name-only upstream/main...HEAD
```

Expected: personal delta is concentrated in dynamic signals and position rebalancing.

2. Keep the personal feature contract narrow:

- `position_adjustment="rebalance"` or equivalent strict rebalance switch remains opt-in.
- dynamic signal callback execution remains opt-in.
- dynamic signal audit JSON remains deterministic.
- strategy snapshot exposure goes through controlled `AccountSnapshot`, not mutable engine state.

3. Do not add new personal-only live surfaces:

```bash
rg -n "create_order|cancel_order|set_leverage|set_margin|private|apiKey|secret|fetch_balance|fetch_positions" C:\Gitlab\Vibe-Trading-perps-personal\agent
```

Expected: no new personal code reaches broker-write or credential paths.

4. Capture remaining personal edge:

- What upstream now has.
- What `perps-personal` still has that upstream does not.
- Which personal feature is worth upstreaming next.
- Which feature should stay private until the model is more realistic.

## Task 3: Choose the Next Upstream Slice

1. Prefer the smallest upstreamable slice:

- Dynamic signal account snapshots, if upstream lacks strategy-safe account state access.
- Dynamic signal callback loop, if snapshots are already accepted.
- Strict position rebalancing, only after maintainers agree that scaling/reducing an existing position belongs in core backtest.
- Shadow tolerance calibration, if issue #1030 remains open and maintainers want real read-only observation handling.

2. Start the branch from upstream main:

```bash
git -C C:\Gitlab\Vibe-Trading fetch upstream --prune
git -C C:\Gitlab\Vibe-Trading worktree add C:\Gitlab\Vibe-Trading-next-slice -b codex/<slice-name> upstream/main
```

Expected: new clean worktree based on current upstream main.

3. Port only the needed code from `perps-personal`.

Use `git show` or manual patching from `perps-personal`, but include only files needed by the chosen slice.

Expected: the branch does not contain private roadmap docs, unrelated README churn, or personal integration merge commits.

4. Run focused checks:

```bash
ruff check <changed files>
git diff --check
```

Expected: focused tests, Ruff, and diff check pass before opening PR.

5. Open the PR with:

- Summary
- Why
- Changes
- Test Plan
- Safety and network risk
- Out of scope
- Rollback

Expected: one PR, one slice, no private branch history.

## Stop Conditions

Stop and ask before continuing if:

- Merge conflicts imply deleting personal dynamic signal or rebalance behavior.
- Upstream changed the backtest engine enough that personal tests no longer describe valid behavior.
- A proposed next slice requires live execution or broker writes.
- A branch would expose credentials, local artifacts, or private roadmap files.
- The only way to proceed is to rewrite `perps-personal` history.

## Recommended Next Action

Do Task 1 first. The branch is currently too far behind upstream to make a reliable next-slice decision from its existing state.

After Task 1 passes, pick the next upstream slice based on the updated diff:

- If dynamic signal snapshots still apply cleanly, upstream that first.
- If upstream already has enough strategy state plumbing, upstream the callback loop.
- Keep strict position rebalancing personal until there is a maintainer-approved issue specifically about scaling/reducing existing positions.
- Keep live execution out of this roadmap.
