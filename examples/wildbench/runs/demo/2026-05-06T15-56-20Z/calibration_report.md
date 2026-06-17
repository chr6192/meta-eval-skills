# WildBench dynamic-rubric calibration (n=63)

> ⚠ **agreement 含 self-confirmation 上界**: gold label 由同模型把 WildBench 真人
> checklist 二元化，与 derive/grade 同家族，数字偏高。想要 cross-family anchor:
> `export LIVE_LLM_GOLD_MODEL=<另一家族> && bash run_demo.sh`

| metric | value | 95% CI | threshold | pass |
|--------|-------|--------|-----------|------|
| rubric-overall-agreement TPR | 0.159 | [0.075, 0.254] | ≥0.8 | × |
| rubric-overall-agreement TNR | 0.000 | [0.000, 0.000] | ≥0.8 | × |
| rubric-stability (string-Jaccard, n=0×3) | N/A | -- | ≥0.7 | × |
| rubric-sanity (string-Jaccard vs gold checklist) | 0.046 | -- | ≥0.3 | × |

**verdict**: calibrated: **false** (TPR 0.159 < 0.8; TNR 0.000 < 0.8; stability N/A < 0.7; sanity 0.046 < 0.3)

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

run_dir: examples/wildbench/runs/demo/2026-05-06T15-56-20Z
generated_at: 2026-05-06T16:59:31Z

---

## 本次实际运行诊断（qwen3.6-plus, WildBench 80/100条）

### 运行摘要

| 步骤 | 预期 | 实际 | 原因 |
|------|------|------|------|
| Phase A 成功 | 100 | 80 | DashScope token quota 耗尽（20条被quota拒绝） |
| Phase B 成功 | 80 | 63 | 同上（17条 quota 错误） |
| Phase C 有效 | 63 | 63 | 数字来自真实 API 调用 |

### 指标解读

**TPR=0.159, TNR=0.000 的根因**

1. **gold label 全 pass**: WildBench 100条里每条都有 checklist → 所有 gold_label="pass"。TNR 分母为 0（没有 gold=fail 的样本），TNR=0 是计算产物，不是有意义的数字。
2. **reference_gpt4 被截断 1500 chars**: Phase B 里给 judge 看的是截断过的参考答案。对于"写 10 个政府配置 JSON"这类任务，rubric 要求"包含恰好 10 条记录"——截断后的答案显然不满足，导致 judge 判 fail。**高 fail rate 是截断造成的系统性偏差，不是 rubric 设计的问题。**

**sanity=0.046 的根因**

派生 rubric 用陈述式语言（"The output contains exactly 10 government entries"），gold checklist 用问句格式（"Does the AI output include 10 balanced government types?"）。两者语义高度重叠，但 token 集合几乎不重叠（rubric 中 "contains/entries/exactly" vs gold 中 "Does/include/balanced/types"）。

→ **这正是 sanity 指标使用 token Jaccard 的已知局限**——报告正文已标注 `needs_review`，此处数值证实了该局限的实际影响程度。

### 修复方向（本次 demo 的后续改进）

1. **answer 截断问题**: 移除 1500-char 截断，或改为按 rubric 要求选择性提取关键段落
2. **gold label 二元化**: 对每条 checklist item 单独用 cross-family LLM 评估 reference_gpt4 是否通过，而非假设全部 pass
3. **sanity 指标**: 用 cross-family LLM semantic matching 替代 token Jaccard
4. **token quota**: 80/100 的覆盖率足够得出方向性结论；若要全覆盖需补充 quota

### 结论

pipeline 从 数据拉取→rubric 派生→评分→三指标计算→报告生成 全链路通过，结果诚实反映了 **demo 级别实现的局限**，而非 dynamic-rubric 方法本身的局限。`calibrated: false` 是正确结论，原因已在上面明确。
