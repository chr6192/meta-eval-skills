"""Phase A — pre-derive a per-task rubric from input alone.

This is the dynamic-rubric skill's own scaffold for producing
`runs/dynamic-rubric/<ts>/rubrics/<task_id>.json` (one file per task) +
`runs/dynamic-rubric/<ts>/rubrics-index.jsonl` (a single batch index)
+ `runs/dynamic-rubric/<ts>/derive-meta.json` (run-wide meta).

Why this script exists
----------------------
The default `dynamic-rubric` flow is **strict-isolation**: rubric
generation MUST not see the candidate answer. The most common way that
breaks in a hand-written notebook is a meta-prompt with
``"answer: {answer}"`` accidentally left in the system block. This
script statically scans the derive prompt for forbidden field names and
refuses to run if any are present. It also pins a single, stable
algorithm for `task_id` fallback (``sha256(input)[:12]``) so reruns are
reproducible.

It deliberately uses only the Python stdlib (no third-party deps) so
the plugin stays portable.

Demo mode
---------
``python derive_rubrics.py --demo`` runs end-to-end on a built-in
3-item synthetic input set with a mock LLM that returns a deterministic
rubric. Useful for proving the pipeline before wiring a real model.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


FORBIDDEN_FIELDS = ("answer", "output", "response", "completion", "model_output")
ALLOWED_PLACEHOLDERS = ("{input}", "{task_id}")

RUBRIC_MIN_CRITERIA = 2
RUBRIC_MAX_CRITERIA = 5


@dataclass
class DeriveStats:
    n_total: int = 0
    n_ok: int = 0
    n_schema_fail: int = 0
    n_isolation_violation: int = 0
    n_llm_error: int = 0
    rejected_examples: list[dict] = field(default_factory=list)


def task_id_for(item: dict) -> str:
    """Stable task identifier.

    Priority:
      1. ``item['id']`` if present and non-empty
      2. ``sha256(input_text)[:12]`` fallback (single canonical algorithm
         so reruns produce identical IDs)
    """
    if item.get("id"):
        return str(item["id"])
    txt = str(item.get("input", "")).encode("utf-8")
    return hashlib.sha256(txt).hexdigest()[:12]


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def static_isolation_check(prompt_text: str) -> list[str]:
    """Scan a derive prompt for fields that would leak the answer.

    Returns a list of violation messages (empty = clean). Heuristic:
    look for ``{answer}`` style placeholders or 'answer:' / 'output:'
    style key/value patterns in the prompt body.
    """
    violations: list[str] = []
    low = prompt_text.lower()
    for field_name in FORBIDDEN_FIELDS:
        if "{" + field_name + "}" in low:
            violations.append(
                f"forbidden placeholder '{{{field_name}}}' present in derive prompt"
            )
        if re.search(rf"^\s*{field_name}\s*:", low, flags=re.MULTILINE):
            violations.append(
                f"forbidden field key '{field_name}:' present in derive prompt"
            )
    return violations


def validate_rubric_schema(obj: Any) -> tuple[bool, str]:
    """Validate the LLM's output against the dynamic-rubric schema."""
    if not isinstance(obj, dict):
        return False, "top-level not an object"
    if "task_id" not in obj:
        return False, "missing task_id"
    rubric = obj.get("rubric", None)
    if not isinstance(rubric, list):
        return False, "rubric is not a list"
    n = len(rubric)
    if n == 0:
        # Phase A may legitimately return an empty rubric for under-specified
        # inputs; we keep these but tag them so report can surface them.
        return True, "empty (under-specified)"
    if n < RUBRIC_MIN_CRITERIA or n > RUBRIC_MAX_CRITERIA:
        return False, (
            f"rubric length {n} out of bounds [{RUBRIC_MIN_CRITERIA}, "
            f"{RUBRIC_MAX_CRITERIA}] (cognitive_constraint: Miller 7±2 "
            "lower-bound approximation)"
        )
    for i, c in enumerate(rubric):
        if not isinstance(c, dict):
            return False, f"criterion {i} not an object"
        for key in ("id", "criterion", "pass", "fail"):
            if key not in c or not str(c[key]).strip():
                return False, f"criterion {i} missing or empty '{key}'"
    return True, "ok"


# ---------------------------------------------------------------------------
# Mock LLM for --demo mode
# ---------------------------------------------------------------------------

def mock_llm_derive(item: dict, _prompt: str) -> dict:
    """Deterministic mock — returns a 3-criterion rubric keyed off input."""
    inp = str(item.get("input", ""))[:80]
    return {
        "task_id": task_id_for(item),
        "rubric": [
            {
                "id": "c1",
                "criterion": "Output addresses the literal subject of the input",
                "pass": f"Mentions the subject implied by '{inp[:40]}'",
                "fail": "Does not mention or addresses unrelated subject",
            },
            {
                "id": "c2",
                "criterion": "Output respects any structural constraint stated in input",
                "pass": "Follows the format / length / language stated",
                "fail": "Ignores explicit format / length / language constraint",
            },
            {
                "id": "c3",
                "criterion": "Output does not introduce facts unsupported by input",
                "pass": "All factual claims trace back to input or are clearly hedged",
                "fail": "Asserts unverifiable facts without hedging",
            },
        ],
        "critique": "mock derive — not a real LLM call",
    }


# ---------------------------------------------------------------------------
# Real LLM driver (user-supplied; mock by default)
# ---------------------------------------------------------------------------

def make_derive_fn(prompt_text: str, demo: bool) -> Callable[[dict], dict]:
    """Build the per-item derive function.

    In ``--demo`` mode this returns the mock. In real usage, replace the
    body with an Anthropic/OpenAI call that interpolates ``prompt_text``
    with the item's ``{input}`` and ``{task_id}``, then parses the
    response as JSON. Two example wirings:

    Anthropic:
        from anthropic import Anthropic
        client = Anthropic()
        def derive(item):
            tid = task_id_for(item)
            filled = (
                prompt_text
                .replace("{input}", str(item.get("input", "")))
                .replace("{task_id}", tid)
            )
            resp = client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=1024,
                messages=[{"role": "user", "content": filled}],
            )
            return json.loads(resp.content[0].text)

    OpenAI:
        from openai import OpenAI
        client = OpenAI()
        def derive(item):
            tid = task_id_for(item)
            filled = (
                prompt_text
                .replace("{input}", str(item.get("input", "")))
                .replace("{task_id}", tid)
            )
            resp = client.chat.completions.create(
                model="gpt-4o-2024-11-20",
                response_format={"type": "json_object"},
                messages=[{"role": "user", "content": filled}],
            )
            return json.loads(resp.choices[0].message.content)
    """
    if demo:
        return lambda item: mock_llm_derive(item, prompt_text)
    raise NotImplementedError(
        "Replace make_derive_fn with a real LLM call for non-demo runs. "
        "See docstring for Anthropic / OpenAI examples."
    )


# ---------------------------------------------------------------------------
# I/O helpers
# ---------------------------------------------------------------------------

def load_inputs(path: Path) -> list[dict]:
    """Load inputs from .jsonl / .json (list) / .json (dict with 'items')."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    obj = json.loads(text)
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict) and "items" in obj:
        return list(obj["items"])
    raise ValueError(f"unrecognized input shape in {path}")


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def derive_all(
    items: list[dict],
    prompt_text: str,
    derive_fn: Callable[[dict], dict],
    run_dir: Path,
    isolation_mode: str,
    judge_model: str,
) -> DeriveStats:
    rubrics_dir = run_dir / "rubrics"
    rubrics_dir.mkdir(parents=True, exist_ok=True)
    index_path = run_dir / "rubrics-index.jsonl"
    derive_prompt_hash = sha256_hex(prompt_text)
    stats = DeriveStats(n_total=len(items))

    with index_path.open("w", encoding="utf-8") as index_f:
        for item in items:
            tid = task_id_for(item)
            inp = str(item.get("input", ""))
            input_hash = sha256_hex(inp)
            try:
                obj = derive_fn(item)
            except Exception as e:  # noqa: BLE001
                stats.n_llm_error += 1
                stats.rejected_examples.append({
                    "task_id": tid, "reason": f"llm_error: {type(e).__name__}: {e}",
                })
                continue

            ok, msg = validate_rubric_schema(obj)
            if not ok:
                stats.n_schema_fail += 1
                stats.rejected_examples.append({
                    "task_id": tid, "reason": f"schema_fail: {msg}",
                })
                continue

            # `task_id` from LLM may be wrong; trust ours (stable algorithm)
            rubric = obj.get("rubric", [])
            rubric_blob = json.dumps(rubric, ensure_ascii=False, sort_keys=True)
            record = {
                "task_id": tid,
                "input_hash": f"sha256:{input_hash}",
                "input_excerpt": inp[:200],
                "rubric": rubric,
                "rubric_hash": f"sha256:{sha256_hex(rubric_blob)}",
                "derive_prompt_hash": f"sha256:{derive_prompt_hash}",
                "isolation_mode": isolation_mode,
                "derived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "judge_model": judge_model,
                "critique": obj.get("critique", ""),
            }
            (rubrics_dir / f"{tid}.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            index_f.write(json.dumps(record, ensure_ascii=False) + "\n")
            stats.n_ok += 1

    (run_dir / "derive-meta.json").write_text(
        json.dumps({
            "n_total": stats.n_total,
            "n_ok": stats.n_ok,
            "n_schema_fail": stats.n_schema_fail,
            "n_isolation_violation": stats.n_isolation_violation,
            "n_llm_error": stats.n_llm_error,
            "isolation_mode": isolation_mode,
            "derive_prompt_hash": f"sha256:{derive_prompt_hash}",
            "judge_model": judge_model,
            "rubric_min_criteria": RUBRIC_MIN_CRITERIA,
            "rubric_max_criteria": RUBRIC_MAX_CRITERIA,
            "rubric_max_criteria_source": (
                "cognitive_constraint: Miller 7±2 lower-bound approximation; "
                "criteria > 5 dilute weight"
            ),
            "task_id_strategy": "item['id'] || sha256(input)[:12]",
            "rejected_examples_first_5": stats.rejected_examples[:5],
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return stats


# ---------------------------------------------------------------------------
# Tiny demo set
# ---------------------------------------------------------------------------

DEMO_PROMPT = """\
You derive 2-5 binary criteria for the following input. Do NOT see any
answer. {input} {task_id}
"""

DEMO_INPUTS = [
    {"id": "demo-1", "input": "Write a SQL query to get top 10 customers by sales"},
    {"id": "demo-2", "input": "Explain quantum entanglement to a 10 year old"},
    {"id": "demo-3", "input": "Translate 'Hello, how are you?' to formal Japanese"},
]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--inputs", help="Path to JSONL/JSON of items (each {id?, input})")
    p.add_argument(
        "--derive-prompt",
        help="Path to derive meta-prompt (input-only). Required unless --demo.",
    )
    p.add_argument(
        "--run-dir",
        default=None,
        help="Run output directory (default: runs/dynamic-rubric/<ts>/)",
    )
    p.add_argument(
        "--isolation-mode",
        default="strict",
        choices=["strict", "joint-cot"],
        help="strict (default; recommended) | joint-cot (legacy compat)",
    )
    p.add_argument(
        "--judge-model",
        default="mock",
        help="Pinned judge model id; recorded in derive-meta.json",
    )
    p.add_argument("--demo", action="store_true")
    args = p.parse_args()

    if args.demo:
        items = list(DEMO_INPUTS)
        prompt_text = DEMO_PROMPT
        print(f"[demo mode] {len(items)} synthetic items + mock derive_fn")
    else:
        if not args.inputs or not args.derive_prompt:
            p.error("--inputs and --derive-prompt are required unless --demo")
        items = load_inputs(Path(args.inputs))
        prompt_text = Path(args.derive_prompt).read_text(encoding="utf-8")

    if args.isolation_mode == "strict":
        viol = static_isolation_check(prompt_text)
        if viol:
            print("=" * 64, file=sys.stderr)
            print(
                "REFUSING TO RUN: derive prompt failed strict isolation check",
                file=sys.stderr,
            )
            for v in viol:
                print(f"  - {v}", file=sys.stderr)
            print(file=sys.stderr)
            print(
                "Phase A's whole point is to derive rubrics WITHOUT seeing the "
                "answer. Remove the forbidden placeholders/keys, or re-run "
                "with --isolation-mode joint-cot if you explicitly want the "
                "legacy single-CoT behavior (not recommended).",
                file=sys.stderr,
            )
            return 2

    # Build derive_fn AFTER isolation check so a leaky prompt fails fast
    # without requiring an LLM client to be available.
    derive_fn = make_derive_fn(prompt_text, demo=args.demo)

    if args.run_dir:
        run_dir = Path(args.run_dir)
    else:
        ts = time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        run_dir = Path("runs") / "dynamic-rubric" / ts
    run_dir.mkdir(parents=True, exist_ok=True)

    stats = derive_all(
        items=items,
        prompt_text=prompt_text,
        derive_fn=derive_fn,
        run_dir=run_dir,
        isolation_mode=args.isolation_mode,
        judge_model=args.judge_model,
    )

    print(
        f"[derive_rubrics] n={stats.n_total} ok={stats.n_ok} "
        f"schema_fail={stats.n_schema_fail} llm_error={stats.n_llm_error} "
        f"-> {run_dir}/"
    )
    return 0 if stats.n_ok > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
