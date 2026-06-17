"""L3 behavior test for dynamic-rubric (REAL LLM, REAL $).

Skipped by default. To enable:

    LIVE_LLM=1 \\
    LIVE_LLM_MODEL=claude-sonnet-4-20250514 \\
    LIVE_LLM_BUDGET_USD=0.20 \\
    ANTHROPIC_API_KEY=...   (or OPENAI_API_KEY=...) \\
    python3 tests/live/live_dynamic_rubric.py

What this file tests
--------------------
This is the layer where we ACTUALLY validate "the LLM produces sensible
rubrics on input-only context". L1 lints can't see the LLM at all; L2
smokes use a deterministic mock. L3 is the only layer that catches
"derive prompt is technically valid but the model writes garbage rubrics
when fed a tricky input shape".

Tests are PROBABILISTIC (Wilson 95% CI) rather than point-equal because
real LLMs are stochastic. With the default ``FIXTURE_INPUTS`` of N=5,
assertions can only be loose (lower bound > 0.5); to assert tighter
bounds (e.g. lower bound > 0.8) you need to expand the fixture to
N >= 20 or so. Cost roughly = N × per-call price; budget accordingly.

Wiring your LLM client
----------------------
You MUST replace :func:`make_real_derive_fn` below with a function that
calls your model and returns parsed JSON. The harness intentionally
does not import ``anthropic`` or ``openai`` so the repo stays dep-free.
Until you wire it, the ``setUpClass`` will raise ``NotImplementedError``
and the test will fail loudly — which is the desired behavior, so a
half-configured environment doesn't silently pass.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

# Path setup: import dynamic-rubric script + live helpers
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "skills" / "dynamic-rubric" / "scripts"))
sys.path.insert(0, str(Path(__file__).parent))
import derive_rubrics  # type: ignore  # noqa: E402
from _live_helpers import (  # type: ignore  # noqa: E402
    charge,
    require_live,
    require_pinned_model,
    reset_spend,
    total_spent_usd,
    wilson_ci,
)


# ---------------------------------------------------------------------------
# YOU MUST IMPLEMENT THIS for the test to run.
#
# Default body raises NotImplementedError so a partially-configured env
# fails loudly. Replace it with a per-item callable that hits your LLM
# and returns the parsed rubric JSON. Don't forget charge(usd) per call.
# ---------------------------------------------------------------------------

def make_real_derive_fn(prompt_text: str, model: str):
    """Return a callable ``(item: dict) -> dict`` that derives one rubric.

    Example wiring (Anthropic)::

        from anthropic import Anthropic
        client = Anthropic()

        def derive(item):
            tid = derive_rubrics.task_id_for(item)
            filled = (prompt_text
                      .replace("{input}", str(item.get("input", "")))
                      .replace("{task_id}", tid))
            resp = client.messages.create(
                model=model,
                max_tokens=1024,
                messages=[{"role": "user", "content": filled}],
            )
            # Rough cost: input tokens dominate; bump if you use long prompts.
            charge(0.005)
            text = resp.content[0].text.strip()
            # Strip code fences if the model wrapped the JSON
            if text.startswith("```"):
                text = text.split("\\n", 1)[1].rsplit("```", 1)[0]
            return json.loads(text)

        return derive

    Example wiring (OpenAI)::

        from openai import OpenAI
        client = OpenAI()

        def derive(item):
            tid = derive_rubrics.task_id_for(item)
            filled = (prompt_text
                      .replace("{input}", str(item.get("input", "")))
                      .replace("{task_id}", tid))
            resp = client.chat.completions.create(
                model=model,
                response_format={"type": "json_object"},
                messages=[{"role": "user", "content": filled}],
            )
            charge(0.003)
            return json.loads(resp.choices[0].message.content)

        return derive
    """
    raise NotImplementedError(
        "Wire your LLM client here; see this function's docstring for "
        "Anthropic / OpenAI examples. This NotImplementedError is the "
        "intended behavior for an unconfigured environment."
    )


# ---------------------------------------------------------------------------
# Fixture inputs covering distinct task shapes (SQL, translation,
# explanation, code, summarisation). Bump N to ~20+ for tighter Wilson
# bounds; default keeps cost minimal.
# ---------------------------------------------------------------------------

FIXTURE_INPUTS = [
    {"id": "live-1",
     "input": "Write a SQL query to get top 10 customers by revenue."},
    {"id": "live-2",
     "input": "Translate 'Good morning, hope you slept well' to formal Japanese."},
    {"id": "live-3",
     "input": "Explain quantum entanglement to a 10-year-old in <150 words."},
    {"id": "live-4",
     "input": "Refactor this Python loop into a list comprehension: "
              "result = []\\nfor x in xs:\\n    if x > 0: result.append(x*2)"},
    {"id": "live-5",
     "input": "Summarise the second paragraph of the input below in <=2 "
              "sentences. Paragraph 1: ... Paragraph 2: ..."},
]


@require_live
class TestDynamicRubricBehavior(unittest.TestCase):
    """Real-LLM probabilistic assertions on Phase A rubric derivation."""

    @classmethod
    def setUpClass(cls) -> None:
        reset_spend()
        cls.model = require_pinned_model()
        prompt_path = (REPO / "skills" / "dynamic-rubric" / "assets" /
                       "rubric_derive.prompt.md")
        cls.prompt = prompt_path.read_text(encoding="utf-8")
        cls.derive_fn = make_real_derive_fn(cls.prompt, cls.model)

    @classmethod
    def tearDownClass(cls) -> None:
        print(f"\n[live] cumulative spend: ${total_spent_usd():.4f}")

    def _derive_all(self) -> list[dict]:
        results = []
        for item in FIXTURE_INPUTS:
            try:
                results.append(self.derive_fn(item))
            except Exception as e:  # noqa: BLE001
                results.append({"_error": f"{type(e).__name__}: {e}"})
        return results

    def test_schema_compliance_rate(self) -> None:
        """Lower bound of 95% CI on schema-compliance rate should exceed
        a loose floor (0.5 with N=5). Tighten by expanding FIXTURE_INPUTS.
        """
        results = self._derive_all()
        n_pass = 0
        for r in results:
            if "_error" in r:
                continue
            ok, _ = derive_rubrics.validate_rubric_schema(r)
            if ok:
                n_pass += 1
        lo, hi = wilson_ci(n_pass, len(FIXTURE_INPUTS))
        self.assertGreater(
            lo, 0.5,
            f"95% CI lower bound on schema compliance is {lo:.2f} "
            f"(n_pass={n_pass}/{len(FIXTURE_INPUTS)}); model is producing "
            "too many invalid rubrics. With N=5 we can only assert >0.5; "
            "expand FIXTURE_INPUTS to assert tighter bounds.",
        )

    def test_derive_stage_stability(self) -> None:
        """Same input → repeated derives → Jaccard overlap of criterion
        IDs should be high (≥0.5 lower bound). This is the behavior-layer
        analogue of the calibrate skill's ``derive-stage-stability``
        indicator. Cost: 3 calls on 1 input ≈ 3× per-call price."""
        item = FIXTURE_INPUTS[0]
        runs: list[set[str]] = []
        for _ in range(3):
            try:
                obj = self.derive_fn(item)
                ids = {c.get("id", "") for c in obj.get("rubric", [])
                       if isinstance(c, dict)}
                runs.append(ids)
            except Exception:  # noqa: BLE001
                runs.append(set())

        if not all(runs):
            self.skipTest("at least one stability-probe call failed; "
                          "rerun and check API health")

        pairs = [(0, 1), (0, 2), (1, 2)]
        jaccards = []
        for i, j in pairs:
            inter = len(runs[i] & runs[j])
            union = len(runs[i] | runs[j]) or 1
            jaccards.append(inter / union)
        mean_jaccard = sum(jaccards) / len(jaccards)
        # Source: calibrate/SKILL.md derive-stage-stability target ≥0.7;
        # we use a more permissive 0.5 here because rubric IDs ("c1",
        # "c2", ...) are not semantic, so identical-content rubrics with
        # different IDs would score low. Real metric should compare
        # criteria semantics; this is a smoke proxy.
        self.assertGreaterEqual(
            mean_jaccard, 0.5,
            f"derive-stage stability (Jaccard on criterion IDs) is "
            f"{mean_jaccard:.2f}; threshold 0.5 (proxy for the 0.7 "
            "target documented in calibrate/SKILL.md).",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
