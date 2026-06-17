"""Phase B — per-criterion scoring with the frozen rubric derived in Phase A.

For each WildBench item: reads the Phase A rubric, fills the Phase B grader
prompt with (input, rubric, reference_gpt4), calls DashScope, writes verdicts.

Usage:
    python3 score_phase_b.py --run-dir runs/demo/<ts>

The run-dir must already contain the Phase A output:
    runs/demo/<ts>/rubrics-index.jsonl
    runs/demo/<ts>/rubrics/<task_id>.json

Input data: wildbench_demo.jsonl (same as Phase A input).

Output: runs/demo/<ts>/verdicts-phase-b.jsonl
        runs/demo/<ts>/score-meta.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# -- path bootstrap --
_REPO_ROOT = Path(__file__).resolve().parents[2]
_META_SCRIPTS = _REPO_ROOT / "skills" / "meta-eval" / "scripts"
if str(_META_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_META_SCRIPTS))

import judge_runner  # noqa: E402
from dashscope_client import MODEL, chat_json  # noqa: E402

GRADER_PROMPT_PATH = (
    _REPO_ROOT / "skills" / "dynamic-rubric" / "assets" / "rubric_grader.prompt.md"
)


def load_rubrics_index(run_dir: Path) -> dict[str, dict]:
    """Load Phase A rubrics-index.jsonl → dict keyed by task_id."""
    index_path = run_dir / "rubrics-index.jsonl"
    if not index_path.exists():
        raise FileNotFoundError(
            f"rubrics-index.jsonl not found in {run_dir}. "
            "Run derive_phase_a.py first."
        )
    rubrics: dict[str, dict] = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        rubrics[rec["task_id"]] = rec
    return rubrics


def load_items(jsonl_path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in jsonl_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def make_grader_fn(rubrics_index: dict[str, dict], grader_prompt: str):
    """Return a judge_fn compatible with judge_runner.run_batch."""

    def grade(item: dict) -> str:
        tid = item["id"]
        rubric_rec = rubrics_index.get(tid)
        if rubric_rec is None:
            raise ValueError(f"no rubric found for task_id={tid}")
        rubric = rubric_rec["rubric"]
        if not rubric:
            return "fail"  # Phase A returned empty rubric (under-specified input)

        MAX_CHARS = 1500  # truncate long inputs/answers to stay within token budget
        inp = str(item.get("input", ""))[:MAX_CHARS]
        ans = str(item.get("reference_gpt4", ""))[:MAX_CHARS]
        filled = (
            grader_prompt
            .replace("{task_id}", tid)
            .replace("{input}", inp)
            .replace("{rubric_json}", json.dumps(rubric, ensure_ascii=False))
            .replace("{answer}", ans)
        )
        result = chat_json(filled)
        # result["verdict"] is "pass" or "fail"
        return result.get("verdict", "fail")

    return grade


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--run-dir", required=True, help="Phase A run directory")
    p.add_argument(
        "--inputs",
        default="wildbench_demo.jsonl",
        help="Input JSONL (default: wildbench_demo.jsonl in cwd)",
    )
    p.add_argument(
        "--grader-prompt",
        default=str(GRADER_PROMPT_PATH),
        help=f"Phase B grader prompt (default: {GRADER_PROMPT_PATH})",
    )
    p.add_argument(
        "--max-workers",
        type=int,
        default=10,
        # source: IO-bound LLM calls; 10 threads is practical for dashscope
        # rate limits. fallback default; override via --max-workers.
        help="Concurrent grader threads (default 10; lower if hitting 429)",
    )
    args = p.parse_args()

    run_dir = Path(args.run_dir)
    if not run_dir.exists():
        print(f"ERROR: run-dir not found: {run_dir}", file=sys.stderr)
        return 2

    grader_prompt_path = Path(args.grader_prompt)
    if not grader_prompt_path.exists():
        print(f"ERROR: grader prompt not found: {grader_prompt_path}", file=sys.stderr)
        return 2
    grader_prompt = grader_prompt_path.read_text(encoding="utf-8")

    inputs_path = Path(args.inputs)
    if not inputs_path.exists():
        # Try relative to script dir
        inputs_path = Path(__file__).parent / args.inputs
    if not inputs_path.exists():
        print(f"ERROR: inputs not found: {args.inputs}. Run prep_data.sh first.", file=sys.stderr)
        return 2

    rubrics_index = load_rubrics_index(run_dir)
    all_items = load_items(inputs_path)

    # Only score items that have a rubric (Phase A may have had errors)
    items_with_rubric = [it for it in all_items if it["id"] in rubrics_index]
    skipped = len(all_items) - len(items_with_rubric)
    if skipped:
        print(f"[score_phase_b] skipping {skipped} items with no Phase A rubric")

    grade_fn = make_grader_fn(rubrics_index, grader_prompt)
    out_path = run_dir / "verdicts-phase-b.jsonl"

    verdicts = judge_runner.run_batch(
        items=items_with_rubric,
        judge_fn=grade_fn,
        out_path=out_path,
        max_workers=args.max_workers,
    )

    n_pass = sum(1 for v in verdicts if v and v.get("verdict") == "pass")
    n_err = sum(1 for v in verdicts if v and v.get("error"))
    n_scored = len(verdicts)
    pass_rate = round(n_pass / n_scored, 3) if n_scored else 0.0

    meta = {
        "n_total": len(all_items),
        "n_scored": n_scored,
        "n_skipped_no_rubric": skipped,
        "n_pass": n_pass,
        "n_error": n_err,
        "pass_rate": pass_rate,
        "judge_model": MODEL,
        "target_model": "gpt-4 (WildBench reference)",
    }
    (run_dir / "score-meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(
        f"[score_phase_b] n={n_scored} errors={n_err} pass_rate={pass_rate} "
        f"-> {out_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
