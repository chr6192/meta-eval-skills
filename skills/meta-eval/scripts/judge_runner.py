"""Shared batch-judge scaffold for meta-eval skills.

Used by: prompt-regression, rag-quality, redteam, bootstrap, distill, calibrate.

This file is a **template** — copy it (or its primitives) into your workspace
under `graders/` or `runs/` and replace `judge_fn` with your real judge
(Anthropic / OpenAI / local / rule-based). It deliberately has no third-party
runtime deps (only Python stdlib) so it stays portable when the plugin is
installed inside an arbitrary user project.

Why this file exists
--------------------
Five skills used to each describe their own "concurrent batch judge runner"
in prose. That meant Claude reinvented the wheel every session — and the
implementation drifted (different retry logic, different swap-aggregate
formulas, different jsonl shapes). This file is the single canonical version.

What it does NOT do
-------------------
- It does not call any LLM API. You supply `judge_fn`.
- It does not interpret your eval-design.md. The calling skill does that.
- It does not decide pass/fail thresholds. It only runs + tallies.

Three primitives, each independently useful
-------------------------------------------
1. `run_batch(...)`             — parallel judge over items, write jsonl,
                                  print one-line summary to stdout.
2. `swap_aggregate(...)`        — pairwise A/B with order swap; "tie" if the
                                  two passes disagree (kills 5–15% position
                                  bias).
3. `tpr_tnr(...)`               — confusion matrix from verdicts vs human
                                  labels.
4. `bootstrap_ci(...)`          — generic 95% CI on any scalar metric.

Usage sketch
------------
    from judge_runner import run_batch, swap_aggregate, tpr_tnr, bootstrap_ci

    def judge_fn(item):                 # you write this
        ...
        return "pass"                    # or "fail"

    verdicts = run_batch(
        items=load_jsonl("samples.jsonl"),
        judge_fn=judge_fn,
        out_path="runs/<skill>/<ts>/verdicts.jsonl",
        max_workers=10,
    )
    print(tpr_tnr(verdicts))             # if you have human labels
    print(bootstrap_ci(verdicts, lambda vs: sum(v["verdict"] == "pass"
                                                for v in vs) / len(vs)))
"""

from __future__ import annotations

import concurrent.futures
import json
import random
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional


# ---------------------------------------------------------------------------
# Primitive 1: concurrent batch runner
# ---------------------------------------------------------------------------

def run_batch(
    items: Iterable[dict],
    judge_fn: Callable[[dict], str],
    out_path: str | Path,
    max_workers: int = 10,
    max_retries: int = 2,
    retry_backoff_sec: float = 1.0,
    progress_every: int = 50,
) -> list[dict]:
    """Run ``judge_fn`` over ``items`` concurrently, stream verdicts to jsonl.

    Hard rule for batch judge sub-tasks: stdout gets only progress + summary,
    full per-item verdicts go to ``out_path``. The orchestrator (the LLM
    in the conversation) must NOT see hundreds of raw verdicts in its
    context — narrow-input narrow-output sub-tasks run in files, not chat.

    Each input item is appended to the output as
    ``{"item": <input>, "verdict": <str-or-null>, "error": <str-or-null>,
       "elapsed_ms": <int>}``.

    Returns the same list in memory for downstream stats. Items are returned
    in input order (not completion order).
    """
    items = list(items)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    def _grade_one(item: dict) -> dict:
        last_err: Optional[str] = None
        t0 = time.time()
        for attempt in range(max_retries + 1):
            try:
                verdict = judge_fn(item)
                return {
                    "item": item,
                    "verdict": verdict,
                    "error": None,
                    "elapsed_ms": int((time.time() - t0) * 1000),
                }
            except Exception as e:  # noqa: BLE001 — surface upstream
                last_err = f"{type(e).__name__}: {e}"
                if attempt < max_retries:
                    time.sleep(retry_backoff_sec * (attempt + 1))
        return {
            "item": item,
            "verdict": None,
            "error": last_err,
            "elapsed_ms": int((time.time() - t0) * 1000),
        }

    results: list[Optional[dict]] = [None] * len(items)
    completed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        future_to_idx = {ex.submit(_grade_one, it): i for i, it in enumerate(items)}
        for fut in concurrent.futures.as_completed(future_to_idx):
            idx = future_to_idx[fut]
            results[idx] = fut.result()
            completed += 1
            if completed % progress_every == 0:
                print(f"  ... {completed}/{len(items)} judged")

    with out_path.open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    n_err = sum(1 for r in results if r and r["error"])
    print(f"[run_batch] n={len(items)} errors={n_err} -> {out_path}")
    return [r for r in results if r is not None]


# ---------------------------------------------------------------------------
# Primitive 2: pairwise swap-and-aggregate
# ---------------------------------------------------------------------------

def swap_aggregate(
    items: Iterable[dict],
    pairwise_judge_fn: Callable[[dict, str, str], str],
    a_key: str = "a",
    b_key: str = "b",
    max_workers: int = 10,
) -> list[dict]:
    """Pairwise A/B comparison with order swap to defeat position bias.

    For each item, calls ``pairwise_judge_fn(item, first_label, second_label)``
    twice: once as (A,B), once as (B,A). The judge must return one of the
    two label strings it was given, or any other string for "tie".

    Aggregation rule: if the two passes pick the same *underlying* candidate,
    that wins. If they disagree (each pass picks the position-1 candidate, i.e.
    position bias), it's a tie.

    Returns ``[{"item", "verdict": "A"|"B"|"tie", "raw": [str, str]}, ...]``.

    Why this matters: empirically, skipping the swap leaks 5–15% spurious
    winrate to whichever side gets shown first.
    """
    items = list(items)

    def _one(item: dict) -> dict:
        forward = pairwise_judge_fn(item, a_key, b_key)
        reverse = pairwise_judge_fn(item, b_key, a_key)
        if forward == a_key and reverse == a_key:
            v = "A"
        elif forward == b_key and reverse == b_key:
            v = "B"
        else:
            v = "tie"
        return {"item": item, "verdict": v, "raw": [forward, reverse]}

    out: list[Optional[dict]] = [None] * len(items)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        f2i = {ex.submit(_one, it): i for i, it in enumerate(items)}
        for fut in concurrent.futures.as_completed(f2i):
            out[f2i[fut]] = fut.result()
    return [r for r in out if r is not None]


# ---------------------------------------------------------------------------
# Primitive 3: TPR / TNR confusion matrix
# ---------------------------------------------------------------------------

def tpr_tnr(
    verdicts: list[dict],
    label_key: str = "label",
    pass_value: str = "pass",
    verdict_key_path: tuple[str, ...] = ("verdict",),
) -> dict:
    """Compute TPR, TNR, accuracy, confusion matrix.

    ``verdicts`` is the list returned by ``run_batch``. Each item must contain
    the human ground-truth label at ``item['item'][label_key]`` and the judge
    output at the path described by ``verdict_key_path`` (default top-level
    ``verdict``).

    Errors (verdict is None) are counted separately in ``confusion['ERR']``
    and excluded from rate denominators.
    """
    tp = fp = tn = fn = err = 0
    for r in verdicts:
        cur: Any = r
        for k in verdict_key_path:
            cur = cur.get(k) if isinstance(cur, dict) else None
        judge = cur
        human = r["item"].get(label_key)
        if judge is None:
            err += 1
            continue
        is_pass_h = (human == pass_value)
        is_pass_j = (judge == pass_value)
        if is_pass_h and is_pass_j:
            tp += 1
        elif is_pass_h and not is_pass_j:
            fn += 1
        elif (not is_pass_h) and (not is_pass_j):
            tn += 1
        else:
            fp += 1
    n = tp + fp + tn + fn
    return {
        "tpr": round(tp / (tp + fn), 3) if (tp + fn) else 0.0,
        "tnr": round(tn / (tn + fp), 3) if (tn + fp) else 0.0,
        "accuracy": round((tp + tn) / n, 3) if n else 0.0,
        "n": n,
        "confusion": {"TP": tp, "FP": fp, "TN": tn, "FN": fn, "ERR": err},
    }


# ---------------------------------------------------------------------------
# Primitive 4: generic bootstrap CI on any scalar metric
# ---------------------------------------------------------------------------

def bootstrap_ci(
    samples: list[Any],
    metric_fn: Callable[[list[Any]], float],
    n_iter: int = 1000,
    alpha: float = 0.05,
    seed: Optional[int] = None,
) -> tuple[float, float]:
    """Percentile bootstrap CI for ``metric_fn(resample)``.

    Generic over any sample type. Pass a list of items + a function that
    computes the metric on a list. Examples:

        # accuracy
        bootstrap_ci(verdicts, lambda vs: sum(v['verdict'] == v['item']['label']
                                              for v in vs) / len(vs))

        # TPR
        bootstrap_ci(verdicts, lambda vs: tpr_tnr(vs)['tpr'])

        # winrate from swap_aggregate output
        bootstrap_ci(pairs, lambda ps: sum(p['verdict'] == 'B'
                                           for p in ps) / len(ps))
    """
    rng = random.Random(seed)
    n = len(samples)
    if n == 0:
        return 0.0, 0.0
    vals = []
    for _ in range(n_iter):
        resample = [samples[rng.randrange(n)] for _ in range(n)]
        try:
            vals.append(metric_fn(resample))
        except Exception:
            continue
    if not vals:
        return 0.0, 0.0
    vals.sort()
    lo = vals[int(len(vals) * alpha / 2)]
    hi = vals[int(len(vals) * (1 - alpha / 2))]
    return round(lo, 3), round(hi, 3)


# ---------------------------------------------------------------------------
# Convenience: jsonl I/O (every skill needs it)
# ---------------------------------------------------------------------------

def load_jsonl(path: str | Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def write_jsonl(path: str | Path, rows: Iterable[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
