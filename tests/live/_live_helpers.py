"""Helpers for L3 behavior tests (real LLM, real $).

These tests are DISABLED BY DEFAULT. Enable with:

    LIVE_LLM=1 \\
    LIVE_LLM_MODEL=claude-sonnet-4-20250514 \\
    LIVE_LLM_BUDGET_USD=0.20 \\
    python3 tests/live/live_dynamic_rubric.py

Design contract
---------------
1. **Default skip.** ``LIVE_LLM`` must be set to "1" / "true" / "yes" / "on"
   to run anything in this folder. CI must NEVER run them by accident.
2. **Pinned model required.** ``LIVE_LLM_MODEL`` must be a fully-pinned
   version (e.g. ``claude-sonnet-4-20250514``); aliases are rejected
   so you can't silently regress when a vendor swaps weights.
3. **Hard budget gate.** ``LIVE_LLM_BUDGET_USD`` is a hard cap. Tests
   call :func:`charge` after each LLM call; if the running total exceeds
   the cap, the test errors out instead of continuing to bill you.
4. **Probabilistic assertions.** Real LLMs are stochastic; tests should
   assert on Wilson 95% CI lower bounds (see :func:`wilson_ci`), not
   point equality.
5. **Bring your own client.** This module does NOT import anthropic or
   openai. Test files must implement their own ``make_*_fn`` factory
   that wires whichever SDK you have installed. This keeps the repo
   dep-free.

What's intentionally NOT here
-----------------------------
- Caching / replay (would defeat the purpose of behavior tests).
- Retry-on-failure (we want flakes to surface, not be hidden).
- A "soft warning" mode (a behavior test either holds or fails the
  build; halfway is worse than nothing).
"""

from __future__ import annotations

import math
import os
import unittest


def live_enabled() -> bool:
    """True iff ``LIVE_LLM`` env var is set to a truthy value."""
    return os.environ.get("LIVE_LLM", "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def require_live(test_obj):
    """Decorator: skip the class/function if ``LIVE_LLM`` is not set."""
    if live_enabled():
        return test_obj
    return unittest.skip("LIVE_LLM env var not set; skipping behavior test")(
        test_obj
    )


def require_pinned_model() -> str:
    """Read ``LIVE_LLM_MODEL`` from env and reject obvious aliases.

    Heuristic: pinned versions for both Anthropic and OpenAI include a
    date suffix and have at least 3 hyphens (e.g.
    ``claude-sonnet-4-20250514``, ``gpt-4o-2024-11-20``). An alias like
    ``claude-sonnet-4`` or ``gpt-4o`` will be rejected.

    This is a soft heuristic; reviewers should still eyeball the value
    in PR descriptions.
    """
    model = os.environ.get("LIVE_LLM_MODEL", "").strip()
    if not model:
        raise RuntimeError(
            "LIVE_LLM_MODEL is required when LIVE_LLM=1. Pin a full version, "
            "e.g. LIVE_LLM_MODEL=claude-sonnet-4-20250514 or "
            "LIVE_LLM_MODEL=gpt-4o-2024-11-20"
        )
    if model.count("-") < 3:
        raise RuntimeError(
            f"LIVE_LLM_MODEL={model!r} looks like an alias (too few hyphens). "
            "Pin the full versioned id including date suffix so behavior is "
            "reproducible across runs."
        )
    return model


# Module-level cumulative spend tracker; reset on each Python process.
_spent_usd: float = 0.0


def reset_spend() -> None:
    """Reset the cumulative spend counter (call in setUpClass if needed)."""
    global _spent_usd
    _spent_usd = 0.0


def charge(usd: float) -> None:
    """Record one LLM call's cost; abort if running total exceeds the cap.

    Test files MUST call this after every LLM call with a (rough)
    cost-in-USD estimate. The actual cost depends on input/output tokens
    and the vendor's price list — being precise is not required, but
    being conservatively over is safer than under.

    The cap is read from ``LIVE_LLM_BUDGET_USD`` (default 0 = no cap;
    not recommended). When exceeded, raises :class:`RuntimeError` to
    fail-fast rather than silently keep billing.
    """
    global _spent_usd
    _spent_usd += usd
    cap = float(os.environ.get("LIVE_LLM_BUDGET_USD", "0") or "0")
    if cap > 0 and _spent_usd > cap:
        raise RuntimeError(
            f"LIVE_LLM_BUDGET_USD exceeded: cumulative ${_spent_usd:.4f} "
            f"> cap ${cap:.4f}. Aborting before further billing. "
            "Raise the cap explicitly if you really mean to spend more."
        )


def total_spent_usd() -> float:
    """Return cumulative spend recorded via :func:`charge` so far."""
    return _spent_usd


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson 95% CI for a binomial proportion (k successes / n trials).

    Use for probabilistic assertions::

        n_pass = sum(1 for x in results if predicate(x))
        lo, _hi = wilson_ci(n_pass, len(results))
        self.assertGreater(lo, 0.70,
            "lower bound of 95% CI on pass rate must exceed 70%")

    The Wilson interval is preferred over normal-approximation Wald CIs
    because it stays inside [0, 1] and gives sane bounds for small n
    (which behavior tests typically have, due to budget constraints).
    """
    if n == 0:
        return 0.0, 1.0
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    margin = (z * math.sqrt(p * (1.0 - p) / n + z2 / (4 * n * n))) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)
