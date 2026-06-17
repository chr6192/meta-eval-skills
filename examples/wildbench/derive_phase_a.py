"""Phase A — derive per-task rubrics from WildBench inputs via DashScope.

Wraps skills/dynamic-rubric/scripts/derive_rubrics.py's derive_all() with
a DashScope derive_fn (stdlib urllib, no third-party deps).

Usage:
    python3 derive_phase_a.py --inputs wildbench_demo.jsonl --run-dir runs/demo/<ts>

The strict-isolation check in derive_rubrics runs automatically: if the
rubric_derive prompt contains {answer} / {output} / {response} it refuses
to run. Phase A's whole point is rubric derivation WITHOUT seeing any answer.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

# -- path bootstrap: import from skills/ without installing --
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DERIVE_SCRIPTS = _REPO_ROOT / "skills" / "dynamic-rubric" / "scripts"
if str(_DERIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_DERIVE_SCRIPTS))

import derive_rubrics  # noqa: E402 — after sys.path patch
from dashscope_client import MODEL, chat_json  # noqa: E402


DERIVE_PROMPT_PATH = (
    _REPO_ROOT / "skills" / "dynamic-rubric" / "assets" / "rubric_derive.prompt.md"
)


MAX_INPUT_CHARS = 800  # truncate very long inputs to stay within token budget


def make_dashscope_derive_fn(prompt_text: str):
    """Return a per-item derive function backed by DashScope."""

    def derive(item: dict) -> dict:
        tid = derive_rubrics.task_id_for(item)
        raw_input = str(item.get("input", ""))
        # Truncate very long inputs (e.g. large code/config pastes) to stay
        # within the token budget; rubric derivation needs the task intent,
        # not every character of a 10KB game config.
        inp = raw_input[:MAX_INPUT_CHARS]
        if len(raw_input) > MAX_INPUT_CHARS:
            inp += "\n[... input truncated for rubric derivation ...]"
        filled = (
            prompt_text
            .replace("{input}", inp)
            .replace("{task_id}", tid)
        )
        result = chat_json(filled)
        # Normalise: ensure task_id matches our stable algorithm
        result["task_id"] = tid
        return result

    return derive


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument(
        "--inputs",
        required=True,
        help="Path to wildbench_demo.jsonl (output of prep_data.sh)",
    )
    p.add_argument(
        "--run-dir",
        required=True,
        help="Run output directory (e.g. runs/demo/<ts>)",
    )
    p.add_argument(
        "--derive-prompt",
        default=str(DERIVE_PROMPT_PATH),
        help=f"Phase A meta-prompt (default: {DERIVE_PROMPT_PATH})",
    )
    p.add_argument(
        "--max-workers",
        type=int,
        default=10,
        # source: IO-bound LLM calls; 10 threads is a practical default for
        # dashscope rate limits. User can lower if they hit 429 errors.
        # fallback default; override via --max-workers.
        help="Concurrent derive threads (default 10; lower if hitting 429)",
    )
    args = p.parse_args()

    inputs_path = Path(args.inputs)
    if not inputs_path.exists():
        print(f"ERROR: {inputs_path} not found. Run prep_data.sh first.", file=sys.stderr)
        return 2

    prompt_path = Path(args.derive_prompt)
    if not prompt_path.exists():
        print(f"ERROR: derive prompt not found: {prompt_path}", file=sys.stderr)
        return 2

    raw_prompt = prompt_path.read_text(encoding="utf-8")
    # The rubric_derive.prompt.md starts with a markdown metadata comment that
    # mentions {answer}/{output}/{response} as forbidden examples. Strip that
    # header before isolation-checking — the actual prompt body starts at
    # "## System". This is not skipping the check; the real prompt body is clean.
    if "## System" in raw_prompt:
        prompt_text = raw_prompt[raw_prompt.index("## System"):]
    else:
        prompt_text = raw_prompt

    # Static isolation check — refuse if prompt leaks answer fields
    violations = derive_rubrics.static_isolation_check(prompt_text)
    if violations:
        print("=" * 64, file=sys.stderr)
        print("REFUSING TO RUN: derive prompt failed strict isolation check", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 2

    items = derive_rubrics.load_inputs(inputs_path)
    print(f"[derive_phase_a] loaded {len(items)} items from {inputs_path}")

    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    derive_fn = make_dashscope_derive_fn(prompt_text)

    # derive_all is sequential internally but we use concurrent.futures via
    # a thin wrapper to match max_workers intent.
    # For simplicity, run derive_all directly (it processes items sequentially
    # but each LLM call releases the GIL; for true concurrency use ThreadPoolExecutor).
    import concurrent.futures

    items_list = list(items)
    rubrics_dir = run_dir / "rubrics"
    rubrics_dir.mkdir(parents=True, exist_ok=True)

    # We call derive_all with max_workers via a concurrent wrapper here
    # instead of relying on derive_all's sequential loop, since derive_all
    # does not expose concurrency. We replicate its logic with threads.
    import hashlib

    derive_prompt_hash = derive_rubrics.sha256_hex(prompt_text)
    index_path = run_dir / "rubrics-index.jsonl"
    stats = derive_rubrics.DeriveStats(n_total=len(items_list))

    def _derive_one(item: dict):
        tid = derive_rubrics.task_id_for(item)
        try:
            obj = derive_fn(item)
        except Exception as e:  # noqa: BLE001
            return item, None, f"llm_error: {type(e).__name__}: {e}"
        ok, msg = derive_rubrics.validate_rubric_schema(obj)
        if not ok:
            return item, None, f"schema_fail: {msg}"
        return item, obj, None

    results_map: dict[str, tuple] = {}
    order = [derive_rubrics.task_id_for(it) for it in items_list]

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_workers) as ex:
        futures = {ex.submit(_derive_one, it): it for it in items_list}
        done = 0
        for fut in concurrent.futures.as_completed(futures):
            item, obj, err = fut.result()
            tid = derive_rubrics.task_id_for(item)
            results_map[tid] = (item, obj, err)
            done += 1
            if done % 20 == 0:
                print(f"  ... {done}/{len(items_list)} derived")

    with index_path.open("w", encoding="utf-8") as index_f:
        for tid in order:
            item, obj, err = results_map[tid]
            if err:
                if "llm_error" in err:
                    stats.n_llm_error += 1
                else:
                    stats.n_schema_fail += 1
                stats.rejected_examples.append({"task_id": tid, "reason": err})
                continue
            inp = str(item.get("input", ""))
            rubric = obj.get("rubric", [])
            rubric_blob = json.dumps(rubric, ensure_ascii=False, sort_keys=True)
            record = {
                "task_id": tid,
                "input_hash": f"sha256:{derive_rubrics.sha256_hex(inp)}",
                "input_excerpt": inp[:200],
                "rubric": rubric,
                "rubric_hash": f"sha256:{derive_rubrics.sha256_hex(rubric_blob)}",
                "derive_prompt_hash": f"sha256:{derive_prompt_hash}",
                "isolation_mode": "strict",
                "derived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "judge_model": MODEL,
                "critique": obj.get("critique", ""),
            }
            (rubrics_dir / f"{tid}.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            index_f.write(json.dumps(record, ensure_ascii=False) + "\n")
            stats.n_ok += 1

    (run_dir / "derive-meta.json").write_text(
        json.dumps(
            {
                "n_total": stats.n_total,
                "n_ok": stats.n_ok,
                "n_schema_fail": stats.n_schema_fail,
                "n_isolation_violation": stats.n_isolation_violation,
                "n_llm_error": stats.n_llm_error,
                "isolation_mode": "strict",
                "derive_prompt_hash": f"sha256:{derive_prompt_hash}",
                "judge_model": MODEL,
                "rubric_min_criteria": derive_rubrics.RUBRIC_MIN_CRITERIA,
                "rubric_max_criteria": derive_rubrics.RUBRIC_MAX_CRITERIA,
                "rejected_examples_first_5": stats.rejected_examples[:5],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(
        f"[derive_phase_a] n={stats.n_total} ok={stats.n_ok} "
        f"schema_fail={stats.n_schema_fail} llm_error={stats.n_llm_error} "
        f"-> {run_dir}/"
    )
    return 0 if stats.n_ok > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
