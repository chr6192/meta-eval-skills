"""Retry Phase A for items that failed in the initial run.

Reads the existing rubrics-index.jsonl, finds items NOT in it,
and re-derives only those. Merges results into the same run-dir.

Usage:
    python3 retry_phase_a.py --run-dir runs/demo/<ts> [--max-workers 2]
"""
from __future__ import annotations
import argparse, concurrent.futures, json, sys, time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DERIVE_SCRIPTS = _REPO_ROOT / "skills" / "dynamic-rubric" / "scripts"
if str(_DERIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_DERIVE_SCRIPTS))

import derive_rubrics
from dashscope_client import MODEL, chat_json

DERIVE_PROMPT_PATH = _REPO_ROOT / "skills" / "dynamic-rubric" / "assets" / "rubric_derive.prompt.md"
MAX_INPUT_CHARS = 800


def make_derive_fn(prompt_text: str):
    def derive(item):
        tid = derive_rubrics.task_id_for(item)
        raw = str(item.get("input", ""))
        inp = raw[:MAX_INPUT_CHARS]
        if len(raw) > MAX_INPUT_CHARS:
            inp += "\n[... truncated ...]"
        filled = prompt_text.replace("{input}", inp).replace("{task_id}", tid)
        result = chat_json(filled, max_retries=3, retry_backoff_sec=3.0)
        result["task_id"] = tid
        return result
    return derive


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run-dir", required=True)
    p.add_argument("--inputs", default="wildbench_demo.jsonl")
    p.add_argument("--max-workers", type=int, default=2)
    args = p.parse_args()

    run_dir = Path(args.run_dir)
    inputs_path = Path(args.inputs)
    if not inputs_path.exists():
        inputs_path = Path(__file__).parent / args.inputs

    # Load already-derived task_ids
    index_path = run_dir / "rubrics-index.jsonl"
    done_ids: set[str] = set()
    if index_path.exists():
        for line in index_path.read_text().splitlines():
            if line.strip():
                done_ids.add(json.loads(line)["task_id"])
    print(f"[retry] {len(done_ids)} already done")

    all_items = [json.loads(l) for l in inputs_path.read_text().splitlines() if l.strip()]
    pending = [it for it in all_items if derive_rubrics.task_id_for(it) not in done_ids]
    print(f"[retry] {len(pending)} items to retry")

    if not pending:
        print("[retry] nothing to do")
        return 0

    raw_prompt = DERIVE_PROMPT_PATH.read_text(encoding="utf-8")
    if "## System" in raw_prompt:
        prompt_text = raw_prompt[raw_prompt.index("## System"):]
    else:
        prompt_text = raw_prompt

    derive_fn = make_derive_fn(prompt_text)
    rubrics_dir = run_dir / "rubrics"
    rubrics_dir.mkdir(parents=True, exist_ok=True)
    derive_prompt_hash = derive_rubrics.sha256_hex(prompt_text)

    n_ok = n_fail = 0

    def _one(item):
        tid = derive_rubrics.task_id_for(item)
        try:
            obj = derive_fn(item)
        except Exception as e:
            return item, None, f"{type(e).__name__}: {e}"
        ok, msg = derive_rubrics.validate_rubric_schema(obj)
        if not ok:
            return item, None, f"schema_fail: {msg}"
        return item, obj, None

    order = [derive_rubrics.task_id_for(it) for it in pending]
    results_map = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_workers) as ex:
        futs = {ex.submit(_one, it): it for it in pending}
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            item, obj, err = fut.result()
            tid = derive_rubrics.task_id_for(item)
            results_map[tid] = (item, obj, err)
            done += 1
            if done % 10 == 0:
                print(f"  ... {done}/{len(pending)} retried")

    with index_path.open("a", encoding="utf-8") as index_f:
        for tid in order:
            item, obj, err = results_map[tid]
            if err:
                print(f"  [fail] {tid}: {err[:80]}")
                n_fail += 1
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
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            index_f.write(json.dumps(record, ensure_ascii=False) + "\n")
            n_ok += 1

    print(f"[retry] ok={n_ok} fail={n_fail}")
    return 0 if n_ok > 0 or not pending else 1


if __name__ == "__main__":
    sys.exit(main())
