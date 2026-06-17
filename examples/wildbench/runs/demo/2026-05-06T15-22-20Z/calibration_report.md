# WildBench dynamic-rubric calibration (n=59)

> ⚠ **agreement 含 self-confirmation 上界**: gold label 由同模型把 WildBench 真人
> checklist 二元化，与 derive/grade 同家族，数字偏高。想要 cross-family anchor:
> `export LIVE_LLM_GOLD_MODEL=<另一家族> && bash run_demo.sh`

| metric | value | 95% CI | threshold | pass |
|--------|-------|--------|-----------|------|
| rubric-overall-agreement TPR | 0.034 | [0.000, 0.085] | ≥0.8 | × |
| rubric-overall-agreement TNR | 0.000 | [0.000, 0.000] | ≥0.8 | × |
| rubric-stability (string-Jaccard, n=10×3) | 0.191 | -- | ≥0.7 | × |
| rubric-sanity (string-Jaccard vs gold checklist) | 0.033 | -- | ≥0.3 | × |

**verdict**: calibrated: **false** (TPR 0.034 < 0.8; TNR 0.000 < 0.8; stability 0.191 < 0.7; sanity 0.033 < 0.3)

## Threshold sources

- **agreement ≥0.8**: skills/calibrate/SKILL.md default ≥0.8
- **stability ≥0.7**: skills/calibrate/SKILL.md rubric-stability sub-flow
- **sanity ≥0.3**: `needs_review` — empirical lower-bound; SequenceMatcher
  token Jaccard is a lossy proxy. Real sanity requires human spot-check.

## Limitations

- **stability / sanity use token Jaccard, not semantic similarity**: token Jaccard
  can miss semantic equivalents that share few surface tokens, e.g.
  'must return valid JSON' vs 'output should be well-formed JSON' (~0.2 Jaccard
  despite identical semantics). It is reproducible and self-bias-free, but
  under-estimates true semantic stability.
  Upgrade: replace `string_jaccard` with a cross-family LLM similarity call.

- **agreement gold label is a simplification**: WildBench gold is a per-item
  checklist (human-authored). This demo sets gold_label=pass for all non-empty
  checklists (assuming reference_gpt4 passes). A proper setup would binarize
  each checklist item with a cross-family judge and aggregate.

run_dir: runs/demo/2026-05-06T15-22-20Z
generated_at: 2026-05-06T15:34:13Z
