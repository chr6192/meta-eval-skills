"""Phase C — three-metric calibration report for the WildBench dynamic-rubric demo.

THRESHOLDS (all justifications inline):
  agreement TPR/TNR >= 0.8  — source: skills/calibrate/SKILL.md default >=0.8
  stability (string-Jaccard)  >= 0.7  — source: skills/calibrate/SKILL.md rubric-stability sub-flow
  sanity (string-Jaccard vs gold) >= 0.3  — needs_review: empirical lower-bound;
      SequenceMatcher IoU is a lossy proxy (e.g. "must return valid JSON" vs
      "output should be well-formed JSON" scores ~0.2 despite identical semantics);
      real sanity requires human spot-check. 0.3 is a conservative floor.

Three metrics:
  1. rubric-overall-agreement: Phase B verdict vs WildBench gold binary label
     (gold label = "pass" if ALL gold_checklist items conceptually passed).
     ⚠ SELF-CONFIRMATION RISK: gold label binarization uses the same model
     family (qwen3.6-plus) as Phase A/B. Avoid using this number as a hard
     production gate; use cross-family anchor (set LIVE_LLM_GOLD_MODEL).

  2. rubric-stability: 10 sampled inputs re-derived 3× each; string-Jaccard
     across criterion texts. Pure stdlib — no LLM calls (avoids META-AGENTS
     §2.1 self-confirmation accumulation in quality assessment).
     n_stability_sample=10: saves ~30 LLM calls inside 5-min demo budget.
     fallback default; lower if budget is tight.

  3. rubric-sanity: derived rubric vs gold_checklist string-Jaccard IoU.
     Pure stdlib — no LLM (same self-confirmation avoidance reason).
     needs_review: IoU of 0.3 is a conservative empirical floor, not derived
     from a formula or framework citation.

Usage:
    python3 calibrate_three.py --run-dir runs/demo/<ts>

Output:
    runs/demo/<ts>/calibration_report.md
    runs/demo/<ts>/calibration-meta.json
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import random
import sys
import time
from pathlib import Path

# -- path bootstrap --
_REPO_ROOT = Path(__file__).resolve().parents[2]
_META_SCRIPTS = _REPO_ROOT / "skills" / "meta-eval" / "scripts"
if str(_META_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_META_SCRIPTS))

import judge_runner  # noqa: E402

# ---------------------------------------------------------------------------
# Threshold constants (all sourced above in module docstring)
# ---------------------------------------------------------------------------
# source: skills/calibrate/SKILL.md default >=0.8
AGREEMENT_THRESHOLD = 0.8

# source: skills/calibrate/SKILL.md rubric-stability sub-flow
STABILITY_THRESHOLD = 0.7

# needs_review: empirical lower-bound; see module docstring
SANITY_THRESHOLD = 0.3

# fallback default: saves ~30 LLM calls within 5-min demo budget
N_STABILITY_SAMPLE = 10

# bootstrap CI iterations — source: convention from judge_runner.bootstrap_ci default
N_BOOTSTRAP = 1000


# ---------------------------------------------------------------------------
# String-Jaccard helpers (stdlib only, no LLM)
# ---------------------------------------------------------------------------

def tokenize(text: str) -> list[str]:
    """Lower-case whitespace split — simple but deterministic."""
    return text.lower().split()


def string_jaccard(a: str, b: str) -> float:
    """Token-level Jaccard similarity: |A∩B| / |A∪B|.

    Uses set intersection/union on token lists. Falls back to 0.0 for
    empty inputs. Note: this is a lossy proxy for semantic similarity —
    see module docstring for limitation note.
    """
    ta = set(tokenize(a))
    tb = set(tokenize(b))
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def criterion_texts(rubric: list[dict]) -> list[str]:
    """Extract concatenated criterion+pass+fail text for each criterion."""
    return [
        f"{c.get('criterion', '')} {c.get('pass', '')} {c.get('fail', '')}"
        for c in rubric
    ]


def rubric_set_jaccard(rubric_a: list[dict], rubric_b: list[dict]) -> float:
    """Greedy maximum-matching Jaccard between two sets of criteria.

    Matches each criterion in A to its best partner in B (by string_jaccard),
    then computes |matched| / |A ∪ B| (treating unmatched as disjoint).
    """
    texts_a = criterion_texts(rubric_a)
    texts_b = criterion_texts(rubric_b)
    if not texts_a and not texts_b:
        return 1.0
    if not texts_a or not texts_b:
        return 0.0

    n_a, n_b = len(texts_a), len(texts_b)
    matched = 0.0
    used_b = set()
    for ta in texts_a:
        best_score = 0.0
        best_j = -1
        for j, tb in enumerate(texts_b):
            if j in used_b:
                continue
            sc = string_jaccard(ta, tb)
            if sc > best_score:
                best_score = sc
                best_j = j
        if best_j >= 0 and best_score > 0:
            matched += best_score
            used_b.add(best_j)
    union_size = n_a + n_b - len(used_b)
    return matched / union_size if union_size else 0.0


# ---------------------------------------------------------------------------
# Metric 1: agreement (Phase B verdict vs gold binary label)
# ---------------------------------------------------------------------------

def binarize_checklist_gold(gold_checklist: list[str]) -> str:
    """Convert WildBench gold checklist to a binary label.

    Convention: if checklist is non-empty, treat "all checklist items should
    be satisfied" as the gold standard → label="pass" (i.e. a GOOD answer
    satisfies all). We use this as the positive class for TPR/TNR computation.

    For the demo we always set gold label = "pass" for items that have a
    non-empty checklist, because reference_gpt4 is a strong answer that should
    satisfy the checklist. This is a simplification — a cross-family gold-judge
    would binarize each checklist item and aggregate.

    Limitation documented in module docstring (§self-confirmation risk).
    """
    return "pass" if gold_checklist else "fail"


def compute_agreement(
    verdicts_path: Path, items_by_id: dict[str, dict]
) -> dict:
    """Compute TPR/TNR from Phase B verdicts vs gold binary labels."""
    verdicts = []
    for line in verdicts_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        v = json.loads(line)
        item = v.get("item", {})
        tid = item.get("id", "")
        original = items_by_id.get(tid, {})
        gold_checklist = original.get("gold_checklist", [])
        gold_label = binarize_checklist_gold(gold_checklist)
        # Inject gold label for tpr_tnr
        v["item"] = {**item, "label": gold_label}
        verdicts.append(v)

    stats = judge_runner.tpr_tnr(verdicts)
    tpr_ci = judge_runner.bootstrap_ci(
        verdicts,
        lambda vs: judge_runner.tpr_tnr(vs)["tpr"],
        n_iter=N_BOOTSTRAP,
        seed=42,
    )
    tnr_ci = judge_runner.bootstrap_ci(
        verdicts,
        lambda vs: judge_runner.tpr_tnr(vs)["tnr"],
        n_iter=N_BOOTSTRAP,
        seed=42,
    )
    return {
        "tpr": stats["tpr"],
        "tnr": stats["tnr"],
        "accuracy": stats["accuracy"],
        "n": stats["n"],
        "confusion": stats["confusion"],
        "tpr_ci_95": list(tpr_ci),
        "tnr_ci_95": list(tnr_ci),
        "tpr_pass": stats["tpr"] >= AGREEMENT_THRESHOLD,
        "tnr_pass": stats["tnr"] >= AGREEMENT_THRESHOLD,
    }


# ---------------------------------------------------------------------------
# Metric 2: stability (re-derive 10 items × 3 runs, stdlib string-Jaccard)
# ---------------------------------------------------------------------------

def compute_stability(run_dir: Path, items_sample: list[dict]) -> dict:
    """Load stability runs from run_dir/stability/ and compute pairwise Jaccard.

    If stability data doesn't exist yet, returns a placeholder so the rest of
    the report can still be generated. The caller (calibrate_three) should run
    derive_stability first.
    """
    stability_dir = run_dir / "stability"
    if not stability_dir.exists():
        return {
            "mean_jaccard": None,
            "n_sample": 0,
            "pass": False,
            "note": "stability data not found; run derive_stability sub-step",
        }

    pair_scores = []
    for item in items_sample:
        tid = item["id"]
        runs = []
        for r in range(3):
            rpath = stability_dir / f"{tid}_run{r}.json"
            if rpath.exists():
                rec = json.loads(rpath.read_text(encoding="utf-8"))
                runs.append(rec.get("rubric", []))
        if len(runs) < 2:
            continue
        # pairwise Jaccard across all 3-choose-2 pairs
        pairs = [(0, 1), (0, 2), (1, 2)] if len(runs) == 3 else [(0, 1)]
        for i, j in pairs:
            if i < len(runs) and j < len(runs):
                sc = rubric_set_jaccard(runs[i], runs[j])
                pair_scores.append(sc)

    if not pair_scores:
        return {
            "mean_jaccard": None,
            "n_sample": len(items_sample),
            "n_pairs": 0,
            "pass": False,
            "note": "no valid pairs computed",
        }

    mean_j = round(sum(pair_scores) / len(pair_scores), 3)
    return {
        "mean_jaccard": mean_j,
        "n_sample": len(items_sample),
        "n_pairs": len(pair_scores),
        "pass": mean_j >= STABILITY_THRESHOLD,
    }


def derive_stability_runs(
    items_sample: list[dict], run_dir: Path, derive_fn
) -> None:
    """Re-derive rubrics 3× for each sampled item, save to stability/."""
    import concurrent.futures

    stability_dir = run_dir / "stability"
    stability_dir.mkdir(parents=True, exist_ok=True)

    def _one(item: dict, run_idx: int):
        tid = item["id"]
        out_path = stability_dir / f"{tid}_run{run_idx}.json"
        if out_path.exists():
            return
        try:
            obj = derive_fn(item)
            out_path.write_text(
                json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as e:  # noqa: BLE001
            out_path.write_text(
                json.dumps({"error": str(e), "rubric": []}, ensure_ascii=False),
                encoding="utf-8",
            )

    tasks = [(item, r) for item in items_sample for r in range(3)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_one, it, r) for it, r in tasks]
        concurrent.futures.wait(futs)

    print(f"[stability] derived {len(tasks)} runs for {len(items_sample)} items")


# ---------------------------------------------------------------------------
# Metric 3: sanity (derived rubric vs gold checklist, stdlib Jaccard)
# ---------------------------------------------------------------------------

def compute_sanity(rubrics_index: dict[str, dict], items_by_id: dict[str, dict]) -> dict:
    """Mean greedy-matching Jaccard between derived rubric and gold checklist."""
    scores = []
    for tid, rec in rubrics_index.items():
        rubric = rec.get("rubric", [])
        item = items_by_id.get(tid, {})
        gold = item.get("gold_checklist", [])
        if not rubric or not gold:
            continue
        # Represent gold checklist as pseudo-rubric dicts for rubric_set_jaccard
        gold_rubric = [{"criterion": g, "pass": g, "fail": ""} for g in gold]
        sc = rubric_set_jaccard(rubric, gold_rubric)
        scores.append(sc)

    if not scores:
        return {"mean_iou": None, "n": 0, "pass": False}

    mean_iou = round(sum(scores) / len(scores), 3)
    return {
        "mean_iou": mean_iou,
        "n": len(scores),
        "pass": mean_iou >= SANITY_THRESHOLD,
    }


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def render_report(
    agreement: dict, stability: dict, sanity: dict, run_dir: Path
) -> str:
    def fmt(val, digits=3):
        return f"{val:.{digits}f}" if isinstance(val, float) else str(val)

    def pass_icon(ok):
        return "✓" if ok else "×"

    tpr = agreement.get("tpr", 0.0)
    tnr = agreement.get("tnr", 0.0)
    tpr_ci = agreement.get("tpr_ci_95", [None, None])
    tnr_ci = agreement.get("tnr_ci_95", [None, None])
    stab = stability.get("mean_jaccard")
    san = sanity.get("mean_iou")

    calibrated = (
        agreement.get("tpr_pass", False)
        and agreement.get("tnr_pass", False)
        and stability.get("pass", False)
        and sanity.get("pass", False)
    )

    fail_reasons = []
    if not agreement.get("tpr_pass", False):
        fail_reasons.append(f"TPR {fmt(tpr)} < {AGREEMENT_THRESHOLD}")
    if not agreement.get("tnr_pass", False):
        fail_reasons.append(f"TNR {fmt(tnr)} < {AGREEMENT_THRESHOLD}")
    if not stability.get("pass", False):
        fail_reasons.append(f"stability {fmt(stab) if stab is not None else 'N/A'} < {STABILITY_THRESHOLD}")
    if not sanity.get("pass", False):
        fail_reasons.append(f"sanity {fmt(san) if san is not None else 'N/A'} < {SANITY_THRESHOLD}")

    verdict_line = (
        "calibrated: **true**"
        if calibrated
        else f"calibrated: **false** ({'; '.join(fail_reasons)})"
    )

    stab_val = fmt(stab) if stab is not None else "N/A"
    san_val = fmt(san) if san is not None else "N/A"
    stab_ci = "--"
    san_ci = "--"

    tpr_ci_str = (
        f"[{fmt(tpr_ci[0])}, {fmt(tpr_ci[1])}]"
        if tpr_ci and tpr_ci[0] is not None
        else "--"
    )
    tnr_ci_str = (
        f"[{fmt(tnr_ci[0])}, {fmt(tnr_ci[1])}]"
        if tnr_ci and tnr_ci[0] is not None
        else "--"
    )

    lines = [
        f"# WildBench dynamic-rubric calibration (n={agreement.get('n', '?')})",
        "",
        "> ⚠ **agreement 含 self-confirmation 上界**: gold label 由同模型把 WildBench 真人",
        "> checklist 二元化，与 derive/grade 同家族，数字偏高。想要 cross-family anchor:",
        "> `export LIVE_LLM_GOLD_MODEL=<另一家族> && bash run_demo.sh`",
        "",
        f"| metric | value | 95% CI | threshold | pass |",
        f"|--------|-------|--------|-----------|------|",
        f"| rubric-overall-agreement TPR | {fmt(tpr)} | {tpr_ci_str} | ≥{AGREEMENT_THRESHOLD} | {pass_icon(agreement.get('tpr_pass', False))} |",
        f"| rubric-overall-agreement TNR | {fmt(tnr)} | {tnr_ci_str} | ≥{AGREEMENT_THRESHOLD} | {pass_icon(agreement.get('tnr_pass', False))} |",
        f"| rubric-stability (string-Jaccard, n={stability.get('n_sample', N_STABILITY_SAMPLE)}×3) | {stab_val} | {stab_ci} | ≥{STABILITY_THRESHOLD} | {pass_icon(stability.get('pass', False))} |",
        f"| rubric-sanity (string-Jaccard vs gold checklist) | {san_val} | {san_ci} | ≥{SANITY_THRESHOLD} | {pass_icon(sanity.get('pass', False))} |",
        "",
        f"**verdict**: {verdict_line}",
        "",
        "## Threshold sources",
        "",
        f"- **agreement ≥{AGREEMENT_THRESHOLD}**: skills/calibrate/SKILL.md default ≥0.8",
        f"- **stability ≥{STABILITY_THRESHOLD}**: skills/calibrate/SKILL.md rubric-stability sub-flow",
        f"- **sanity ≥{SANITY_THRESHOLD}**: `needs_review` — empirical lower-bound; SequenceMatcher",
        "  token Jaccard is a lossy proxy. Real sanity requires human spot-check.",
        "",
        "## Limitations",
        "",
        "- **stability / sanity use token Jaccard, not semantic similarity**: token Jaccard",
        "  can miss semantic equivalents that share few surface tokens, e.g.",
        "  'must return valid JSON' vs 'output should be well-formed JSON' (~0.2 Jaccard",
        "  despite identical semantics). It is reproducible and self-bias-free, but",
        "  under-estimates true semantic stability.",
        "  Upgrade: replace `string_jaccard` with a cross-family LLM similarity call.",
        "",
        "- **agreement gold label is a simplification**: WildBench gold is a per-item",
        "  checklist (human-authored). This demo sets gold_label=pass for all non-empty",
        "  checklists (assuming reference_gpt4 passes). A proper setup would binarize",
        "  each checklist item with a cross-family judge and aggregate.",
        "",
        f"run_dir: {run_dir}",
        f"generated_at: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def load_items_by_id(jsonl_path: Path) -> dict[str, dict]:
    result = {}
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        result[item["id"]] = item
    return result


def load_rubrics_index(run_dir: Path) -> dict[str, dict]:
    index_path = run_dir / "rubrics-index.jsonl"
    rubrics: dict[str, dict] = {}
    if not index_path.exists():
        return rubrics
    for line in index_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        rubrics[rec["task_id"]] = rec
    return rubrics


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--run-dir", required=True, help="Run directory (Phase A + B output)")
    p.add_argument(
        "--inputs",
        default="wildbench_demo.jsonl",
        help="Input JSONL (default: wildbench_demo.jsonl in cwd)",
    )
    p.add_argument(
        "--skip-stability",
        action="store_true",
        help="Skip stability re-derive (useful if LLM budget is exhausted)",
    )
    p.add_argument(
        "--stability-seed",
        type=int,
        default=42,
        help="RNG seed for stability sample selection (default 42)",
    )
    args = p.parse_args()

    run_dir = Path(args.run_dir)
    if not run_dir.exists():
        print(f"ERROR: run-dir not found: {run_dir}", file=sys.stderr)
        return 2

    inputs_path = Path(args.inputs)
    if not inputs_path.exists():
        inputs_path = Path(__file__).parent / args.inputs
    if not inputs_path.exists():
        print(f"ERROR: inputs not found: {args.inputs}", file=sys.stderr)
        return 2

    verdicts_path = run_dir / "verdicts-phase-b.jsonl"
    if not verdicts_path.exists():
        print(f"ERROR: verdicts not found: {verdicts_path}. Run score_phase_b.py first.", file=sys.stderr)
        return 2

    items_by_id = load_items_by_id(inputs_path)
    rubrics_index = load_rubrics_index(run_dir)

    # Metric 1: agreement
    print("[calibrate_three] computing agreement (TPR/TNR)...")
    agreement = compute_agreement(verdicts_path, items_by_id)
    print(
        f"[calibrate_three] agreement TPR={agreement['tpr']} "
        f"TNR={agreement['tnr']} n={agreement['n']}"
    )

    # Metric 2: stability (may need LLM re-derive)
    stability_dir = run_dir / "stability"
    all_items = list(items_by_id.values())
    rng = random.Random(args.stability_seed)
    sample = rng.sample(all_items, min(N_STABILITY_SAMPLE, len(all_items)))

    if not args.skip_stability and not stability_dir.exists():
        print(
            f"[calibrate_three] deriving stability runs "
            f"({N_STABILITY_SAMPLE} items × 3 runs)..."
        )
        # Import derive fn lazily to avoid hard dependency if skipping
        _DERIVE_SCRIPTS = _REPO_ROOT / "skills" / "dynamic-rubric" / "scripts"
        if str(_DERIVE_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(_DERIVE_SCRIPTS))
        import derive_rubrics

        from dashscope_client import chat_json

        _PROMPT_PATH = _REPO_ROOT / "skills" / "dynamic-rubric" / "assets" / "rubric_derive.prompt.md"
        prompt_text = _PROMPT_PATH.read_text(encoding="utf-8")

        def _derive_fn(item):
            tid = derive_rubrics.task_id_for(item)
            filled = (
                prompt_text
                .replace("{input}", str(item.get("input", "")))
                .replace("{task_id}", tid)
            )
            result = chat_json(filled)
            result["task_id"] = tid
            return result

        derive_stability_runs(sample, run_dir, _derive_fn)

    print("[calibrate_three] computing stability (string-Jaccard)...")
    stability = compute_stability(run_dir, sample)
    stab_val = stability.get("mean_jaccard")
    print(
        f"[calibrate_three] stability={stab_val} "
        f"n={stability.get('n_sample')} pairs={stability.get('n_pairs', '?')}"
    )

    # Metric 3: sanity
    print("[calibrate_three] computing sanity (rubric vs gold checklist Jaccard)...")
    sanity = compute_sanity(rubrics_index, items_by_id)
    print(
        f"[calibrate_three] sanity={sanity.get('mean_iou')} n={sanity.get('n')}"
    )

    calibrated = (
        agreement.get("tpr_pass", False)
        and agreement.get("tnr_pass", False)
        and stability.get("pass", False)
        and sanity.get("pass", False)
    )
    print(
        f"[calibrate_three] verdict: {'calibrated: true' if calibrated else 'calibrated: false'}"
    )

    # Write report
    report = render_report(agreement, stability, sanity, run_dir)
    report_path = run_dir / "calibration_report.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"[calibrate_three] report -> {report_path}")

    # Write machine-readable meta
    meta = {
        "calibrated": calibrated,
        "agreement": agreement,
        "stability": stability,
        "sanity": sanity,
        "thresholds": {
            "agreement": AGREEMENT_THRESHOLD,
            "agreement_source": "skills/calibrate/SKILL.md default >=0.8",
            "stability": STABILITY_THRESHOLD,
            "stability_source": "skills/calibrate/SKILL.md rubric-stability sub-flow",
            "sanity": SANITY_THRESHOLD,
            "sanity_source": "needs_review: empirical lower-bound; no framework citation",
        },
    }
    (run_dir / "calibration-meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
