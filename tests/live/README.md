# tests/live/

L3 — **behavior tests with real LLM calls**. Default: skipped.

## What lives here

| File                       | Purpose                                                           |
|----------------------------|-------------------------------------------------------------------|
| `_live_helpers.py`         | shared infra: `require_live`, model-pin guard, budget gate, Wilson CI |
| `live_dynamic_rubric.py`   | example: schema-compliance + derive-stage-stability on real model |

Add new files as `live_<skill>.py`; `tests/run_all.py --layer live` will
auto-discover them.

## Why a separate layer

| Layer  | Catches                                  | Cost / latency       | When to run            |
|--------|------------------------------------------|----------------------|------------------------|
| L1 lint  | repo-wide static rules (protocol / numeric discipline) | ~0.5s, $0          | every commit           |
| L2 smoke | per-skill interface contracts via mock | ~5s, $0              | every commit / pre-push |
| L3 live  | real-LLM behavior (the LLM itself, not just our scaffold) | minutes, $0.01–$1   | pre-release / on demand |

L1+L2 prove "our scaffold is correct given any model"; L3 proves "with a
**specific** model we get sensible outputs". Confusing the two leads to
either flaky CI (running L3 on every commit) or false confidence (skipping
L3 entirely and shipping a regressed prompt).

## Enable

Four env vars are required. Missing any of them makes the layer
fail-fast rather than silently skip.

```bash
# Switch the gate on
export LIVE_LLM=1

# Pin the exact model version (aliases like "claude-sonnet-4" are rejected)
export LIVE_LLM_MODEL=claude-sonnet-4-20250514     # or gpt-4o-2024-11-20

# Hard cap on cumulative spend in this Python process
export LIVE_LLM_BUDGET_USD=0.20

# Plus your provider's API key
export ANTHROPIC_API_KEY=sk-ant-...                # or OPENAI_API_KEY
```

Then run:

```bash
# A single live test file
python3 tests/live/live_dynamic_rubric.py -v

# All live files (also runs L1+L2; L3 may still skip if make_real_derive_fn
# is not implemented for that skill)
python3 tests/run_all.py --layer all
```

## Wiring your LLM client

`_live_helpers.py` deliberately does NOT import `anthropic` / `openai`
so the repo stays dep-free. Each `live_*.py` file has a
`make_real_*_fn` factory you must implement. Worked examples are in
the docstring of `live_dynamic_rubric.make_real_derive_fn`. Don't
forget to call `charge(usd)` after every model call so the budget gate
can do its job.

## Probabilistic assertions

Real LLMs are stochastic. Assertions in this layer should use
`wilson_ci(k, n)` (Wilson 95% CI) and assert on the **lower bound**,
not on point values:

```python
n_pass = sum(1 for r in results if predicate(r))
lo, _hi = wilson_ci(n_pass, len(results))
self.assertGreater(lo, 0.7, "95% CI lower bound on pass rate < 70%")
```

The default `FIXTURE_INPUTS` is N=5 (cost-minimal). With N=5, the
tightest sensible lower-bound assertion is `> 0.5`; to assert `> 0.7`
you typically need N ≥ 20. Plan budget accordingly.

## What this layer is NOT for

- **Replay / caching.** That would defeat the purpose. If you need a
  fixed-input regression check, write an L2 smoke with a recorded
  fixture and a mock judge.
- **Retry-on-failure.** Flaky tests should surface as flakes; hiding
  flakes hides regressions.
- **Acceptance gating in CI.** Cheap CI runs L1+L2; L3 is for nightly /
  pre-release / explicit human runs.
