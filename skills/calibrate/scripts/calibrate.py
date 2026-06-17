"""Calibration scaffold — copy to `graders/calibrate.py` in your workspace,
then replace `judge_fn` with your real judge.

Out of the box this file is runnable in demo mode (no API key needed):

    python calibrate.py --demo

Demo mode uses a mock judge to prove the pipeline works end-to-end.
Real usage:

    python calibrate.py --data labels.json --split dev
    python calibrate.py --data labels.json --split dev --bootstrap

`labels.json` is either a JSON list or `{"items": [...]}`. Each item must
include a `label` field of `"Pass"` or `"Fail"` (human ground truth) and
whatever fields your `judge_fn` needs to score the item.
"""

import argparse
import concurrent.futures
import json
import os
import random
from pathlib import Path


# ---------------------------------------------------------------------------
# judge_fn — replace this with your real judge. Three ready-made options
# below: (1) mock (default, no API), (2) OpenAI-compatible, (3) Anthropic.
# ---------------------------------------------------------------------------

def judge_fn(item: dict) -> str:
    """Return 'Pass' or 'Fail' for one item.

    Default: mock judge that agrees with `item['label']` 80% of the time.
    Useful for proving the pipeline runs before wiring a real LLM.
    """
    true_label = item.get("label", "Pass")
    return true_label if random.random() < 0.8 else (
        "Fail" if true_label == "Pass" else "Pass"
    )


# --- Example 1: OpenAI-compatible judge (uncomment and adapt) --------------
# from openai import OpenAI
# _client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
# _prompt = Path("graders/helpful.prompt.md").read_text()
#
# def judge_fn(item: dict) -> str:
#     resp = _client.chat.completions.create(
#         model="gpt-4o-2024-11-20",   # pin the exact version
#         messages=[
#             {"role": "system", "content": _prompt},
#             {"role": "user", "content": item["agent_output"]},
#         ],
#         response_format={"type": "json_object"},
#     )
#     return json.loads(resp.choices[0].message.content)["result"]


# --- Example 2: Anthropic judge (uncomment and adapt) ----------------------
# from anthropic import Anthropic
# _client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
# _prompt = Path("graders/helpful.prompt.md").read_text()
#
# def judge_fn(item: dict) -> str:
#     resp = _client.messages.create(
#         model="claude-sonnet-4-20250514",   # pin the exact version
#         max_tokens=512,
#         system=_prompt,
#         messages=[{"role": "user", "content": item["agent_output"]}],
#     )
#     text = resp.content[0].text
#     return "Pass" if '"result": "Pass"' in text else "Fail"


# ---------------------------------------------------------------------------
# Calibration primitives — rarely need editing.
# ---------------------------------------------------------------------------

def _confusion_metrics(tp: int, fp: int, tn: int, fn: int) -> dict:
    """Derive TPR/TNR/accuracy from raw counts."""
    tpr = tp / (tp + fn) if (tp + fn) else 0
    tnr = tn / (tn + fp) if (tn + fp) else 0
    n = tp + tn + fp + fn
    accuracy = (tp + tn) / n if n else 0
    return {
        "tpr": round(tpr, 3),
        "tnr": round(tnr, 3),
        "accuracy": round(accuracy, 3),
        "n": n,
        "confusion": {"TP": tp, "FP": fp, "TN": tn, "FN": fn},
    }


def calibrate(data: list[dict], label_key: str = "label",
              max_workers: int = 10, stratify_key: str | None = None) -> dict:
    """Run judge on each item in parallel, compute TPR/TNR + disagreements.

    If stratify_key is provided (or items contain a 'difficulty' field),
    also reports per-stratum TPR/TNR to detect the "progress illusion":
    aggregate metrics that look good but hide near-random performance on
    boundary/hard samples.
    """
    tp = fp = tn = fn = 0
    disagreements = []
    strata: dict[str, dict] = {}  # stratum -> {tp, fp, tn, fn}

    effective_stratify = stratify_key or (
        "difficulty" if data and "difficulty" in data[0] else None
    )

    def grade_one(item):
        try:
            verdict = judge_fn(item)
        except Exception as e:
            return item, None, str(e)
        return item, verdict, None

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        for item, verdict, err in ex.map(grade_one, data):
            human = item.get(label_key)
            if err or verdict is None:
                disagreements.append({"id": item.get("id"),
                                       "type": "error",
                                       "error": err})
                continue

            stratum = item.get(effective_stratify, "_all") if effective_stratify else "_all"
            if stratum not in strata:
                strata[stratum] = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}

            if human == "Pass" and verdict == "Pass":
                tp += 1
                strata[stratum]["tp"] += 1
            elif human == "Pass" and verdict == "Fail":
                fn += 1
                strata[stratum]["fn"] += 1
                disagreements.append({"id": item.get("id"),
                                       "type": "FalseFail",
                                       "human": human,
                                       "judge": verdict})
            elif human == "Fail" and verdict == "Fail":
                tn += 1
                strata[stratum]["tn"] += 1
            elif human == "Fail" and verdict == "Pass":
                fp += 1
                strata[stratum]["fp"] += 1
                disagreements.append({"id": item.get("id"),
                                       "type": "FalsePass",
                                       "human": human,
                                       "judge": verdict})

    result = _confusion_metrics(tp, fp, tn, fn)
    result["disagreements"] = disagreements

    if effective_stratify and len(strata) > 1:
        result["stratified"] = {
            "key": effective_stratify,
            "strata": {
                k: _confusion_metrics(v["tp"], v["fp"], v["tn"], v["fn"])
                for k, v in sorted(strata.items())
            },
        }

    return result


def bootstrap_ci(data: list[dict], judge_fn, label_key: str = "label",
                 n_iter: int = 1000, alpha: float = 0.05) -> tuple[float, float]:
    """Bootstrap 95% CI on accuracy."""
    accuracies = []
    for _ in range(n_iter):
        sample = [random.choice(data) for _ in range(len(data))]
        correct = 0
        for item in sample:
            try:
                if judge_fn(item) == item.get(label_key):
                    correct += 1
            except Exception:
                continue
        accuracies.append(correct / len(sample))
    accuracies.sort()
    lo = accuracies[int(n_iter * alpha / 2)]
    hi = accuracies[int(n_iter * (1 - alpha / 2))]
    return round(lo, 3), round(hi, 3)


def rogan_gladen(p_observed: float, tpr: float, tnr: float) -> float:
    """Correct an observed Pass rate for judge bias."""
    denom = tpr + tnr - 1
    if denom <= 0:
        return p_observed
    return max(0.0, min(1.0, (p_observed + tnr - 1) / denom))


# ---------------------------------------------------------------------------
# Tiny demo set — lets `python calibrate.py --demo` run with zero setup.
# ---------------------------------------------------------------------------

DEMO_DATA = [
    {"id": f"demo-{i}", "label": "Pass", "agent_output": "ok",
     "difficulty": "easy" if i < 5 else ("boundary" if i < 10 else "hard")}
    for i in range(15)
] + [
    {"id": f"demo-{i+15}", "label": "Fail", "agent_output": "bad",
     "difficulty": "easy" if i < 5 else ("boundary" if i < 10 else "hard")}
    for i in range(15)
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", help="Path to JSON of items (list or {items: [...]})")
    parser.add_argument("--demo", action="store_true",
                        help="Run on a built-in 30-item mock dataset (no API key needed)")
    parser.add_argument("--split", default="dev",
                        help="Used in output filename only")
    parser.add_argument("--out", default=None,
                        help="Output JSON path (default: calibration_<split>.json)")
    parser.add_argument("--label-key", default="label")
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--bootstrap", action="store_true",
                        help="Also compute bootstrap 95% CI on accuracy")
    parser.add_argument("--stratify", default=None,
                        help="Field name to stratify items by difficulty "
                             "(e.g. 'difficulty'). Reports per-stratum TPR/TNR "
                             "to detect the 'progress illusion' — aggregate "
                             "metrics hiding near-random boundary performance. "
                             "Auto-detects 'difficulty' field if present.")
    args = parser.parse_args()

    if args.demo:
        random.seed(0)
        data = DEMO_DATA
        print(f"[demo mode] using built-in mock dataset of {len(data)} items")
    else:
        if not args.data:
            parser.error("--data is required unless --demo is set")
        data = json.loads(Path(args.data).read_text())
        if isinstance(data, dict):
            data = data.get("items", list(data.values()))

    result = calibrate(data, label_key=args.label_key,
                       max_workers=args.workers, stratify_key=args.stratify)

    if args.bootstrap:
        lo, hi = bootstrap_ci(data, judge_fn, label_key=args.label_key)
        result["accuracy_ci_95"] = [lo, hi]

    out = args.out or f"calibration_{args.split}.json"
    Path(out).write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"TPR={result['tpr']} TNR={result['tnr']} acc={result['accuracy']} n={result['n']}")

    if "stratified" in result:
        print(f"\n[stratified by '{result['stratified']['key']}'] "
              f"progress-illusion diagnostic:")
        for stratum, metrics in result["stratified"]["strata"].items():
            flag = ""
            if metrics["tpr"] < 0.6 or metrics["tnr"] < 0.6:
                flag = " ⚠ near-random"
            print(f"  {stratum:12s}  TPR={metrics['tpr']}  TNR={metrics['tnr']}  "
                  f"n={metrics['n']}{flag}")

    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
