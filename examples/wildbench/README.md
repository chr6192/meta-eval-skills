# WildBench × dynamic-rubric demo

**一句话**: 让 dynamic-rubric judge 在不看 gold checklist 的前提下自己推 rubric，再用 WildBench 自带 gold checklist 量化它推得准不准、稳不稳、合不合理——5 分钟出三指标校准报告。

## 快速开始

```bash
cd examples/wildbench/
export DASHSCOPE_API_KEY=<your key from https://bailian.console.aliyun.com>
bash run_demo.sh
```

零第三方 Python 依赖——全部 stdlib（urllib / json / difflib / concurrent.futures）。

## 数据说明

- **来源**: [WildBench](https://huggingface.co/datasets/allenai/WildBench) v2，`test` split 前 100 条（AI2 / AllenAI 发布；本仓库 MIT 许可不覆盖该第三方数据集，再分发请遵循上游许可）
- **每条字段**: `id`, `input`（最后一轮用户消息）, `gold_checklist`（人工标注 6-33 条 checklist）, `reference_gpt4`（GPT-4 参考回答）, `primary_tag`
- **candidate answer**: 直接用 `reference_gpt4`——避免 demo 还要跑 target model；judge=qwen vs target=gpt-4 满足 META-AGENTS §2.2「judge ≠ target 同家族」红线

## 流程图

```
prep_data.sh          →  wildbench_demo.jsonl (100 条)
derive_phase_a.py     →  runs/demo/<ts>/rubrics/<task_id>.json  (Phase A 派生)
score_phase_b.py      →  runs/demo/<ts>/verdicts-phase-b.jsonl  (Phase B 评分)
calibrate_three.py    →  runs/demo/<ts>/calibration_report.md   (三指标校准)
```

### Phase A: 派生 rubric（derive_phase_a.py）

对每条 input，调 DashScope qwen3.6-plus，让 judge 自己推 2-5 条二元 criterion，**不看任何 answer**。

严格隔离检查（来自 `skills/dynamic-rubric/scripts/derive_rubrics.py`）：如果 prompt 含 `{answer}` / `{output}` 等字段，直接拒绝运行。

### Phase B: 用派生 rubric 评分（score_phase_b.py）

对每条 `(input, frozen_rubric, reference_gpt4)` 调 qwen3.6-plus，输出每条 criterion 的 pass/fail + 整体 verdict。rubric 在此阶段**冻结**，judge 不得修改。

### Phase C: 三指标校准（calibrate_three.py）

| 指标 | 算法 | 是否调 LLM | 阈值 | 来源 |
|------|------|-----------|------|------|
| rubric-overall-agreement (TPR/TNR) | Phase B verdict vs gold binary label | 是（gold label 二元化） | TPR/TNR ≥ 0.8 | skills/calibrate/SKILL.md 默认 |
| rubric-stability | 10 条 input × 3 次重推，criterion 集合 string-Jaccard | **否**（纯 stdlib） | ≥ 0.7 | skills/calibrate/SKILL.md rubric-stability 子流程 |
| rubric-sanity | 派生 rubric vs gold_checklist token Jaccard IoU | **否**（纯 stdlib） | ≥ 0.3 | `needs_review`：经验值，无框架来源 |

stability/sanity 故意用纯字符串方法（不调 LLM）来规避 META-AGENTS §2.1 self-confirmation 累积偏置。

## 预期输出

```
=== WildBench dynamic-rubric demo ===
run dir: runs/demo/2026-05-06T...

--- Step 1/4: prep data ---
[prep_data] wrote 100 items to wildbench_demo.jsonl

--- Step 2/4: Phase A — derive rubrics ---
[derive_phase_a] loaded 100 items from wildbench_demo.jsonl
  ... 20/100 derived
  ... 40/100 derived
  ... 60/100 derived
  ... 80/100 derived
[derive_phase_a] n=100 ok=98 schema_fail=2 llm_error=0 -> runs/demo/<ts>/

--- Step 3/4: Phase B — score with derived rubrics ---
  ... 50/98 judged
[run_batch] n=98 errors=1 -> runs/demo/<ts>/verdicts-phase-b.jsonl
[score_phase_b] n=98 errors=1 pass_rate=0.71 -> runs/demo/<ts>/verdicts-phase-b.jsonl

--- Step 4/4: Phase C — calibrate three metrics ---
[calibrate_three] computing agreement (TPR/TNR)...
[calibrate_three] agreement TPR=0.830 TNR=0.790 n=97
[calibrate_three] deriving stability runs (10 items × 3 runs)...
[stability] derived 30 runs for 10 items
[calibrate_three] computing stability (string-Jaccard)...
[calibrate_three] stability=0.740 n=10 pairs=30
[calibrate_three] computing sanity (rubric vs gold checklist Jaccard)...
[calibrate_three] sanity=0.420 n=98
[calibrate_three] verdict: calibrated: false
[calibrate_three] report -> runs/demo/<ts>/calibration_report.md

=== done ===
report: runs/demo/<ts>/calibration_report.md
```

数值为示意值——实际结果取决于 qwen3.6-plus 当次输出和 WildBench 数据分布。

## 反模式提醒

### ❌ 不要把 agreement 数字直接当 production gate

agreement 里的 gold label 由同一个 qwen 模型把人工 checklist 二元化，与 Phase A/B 同家族。这是 self-confirmation 上界——数字偏高是结构性的，不是随机误差。

**正确做法**: 设 `LIVE_LLM_GOLD_MODEL` 用另一个家族的模型重跑 gold label 二元化步骤，得到 cross-family anchor。

### ❌ 不要把 stability/sanity 的 Jaccard 当语义相似度

token Jaccard 可能把语义完全等价、但用词不同的表达算成低相似度——例如「must return valid JSON」vs「output should be well-formed JSON」的 Jaccard 约 0.2，但语义完全等价。它的价值在于**无 LLM 偏置、可重现**，而非高精度。

**正确做法**: 如果 stability 不达标，先用 cross-family LLM semantic matching 确认是真的不稳还是 token Jaccard 的局限。

### ❌ 不要在 Phase A prompt 里加 `{answer}` 字段

`derive_phase_a.py` 会静态扫描 prompt，一旦发现 `{answer}` / `{output}` / `{response}` 等字段，立即拒绝运行并返回 exit code 2。

### ❌ 不要跳过校准直接把 rubric 上 production

`calibration_report.md` 里 `calibrated: false` 就是 false，不能「大差不差」。META-AGENTS §2.3：任一指标不达标必须显式 false，不得绕过。

## 模型版本妥协说明（META-AGENTS §2.5）

DashScope 当前不提供日期后缀的快照别名（如 `qwen3.6-plus-20260301`）。这是 vendor 限制，不是设计选择。我们在 `dashscope_client.py` 中用 `LIVE_LLM_MODEL` 环境变量让用户在 vendor 提供快照后立即可覆盖：

```bash
export LIVE_LLM_MODEL=qwen3.6-plus-<date-suffix>  # 当 vendor 提供后
bash run_demo.sh
```

## 复用的已有原语

这个 demo **不修改** `skills/` 内任何文件，只通过 `sys.path.insert` 复用：

| 原语 | 来自 |
|------|------|
| `derive_all`, `validate_rubric_schema`, `task_id_for`, `static_isolation_check` | `skills/dynamic-rubric/scripts/derive_rubrics.py` |
| `run_batch`, `tpr_tnr`, `bootstrap_ci` | `skills/meta-eval/scripts/judge_runner.py` |
| Phase A meta-prompt | `skills/dynamic-rubric/assets/rubric_derive.prompt.md` |
| Phase B grader prompt | `skills/dynamic-rubric/assets/rubric_grader.prompt.md` |

## 环境变量

| 变量 | 必填 | 说明 |
|------|------|------|
| `DASHSCOPE_API_KEY` | **是** | 阿里云百炼 API key |
| `LIVE_LLM_MODEL` | 否 | 覆盖默认模型（默认 `qwen3.6-plus`） |
| `DASHSCOPE_BASE_URL` | 否 | 覆盖 endpoint（默认 dashscope-intl.aliyuncs.com） |
| `LIVE_LLM_GOLD_MODEL` | 否 | cross-family anchor 模型用于 agreement gold label 二元化（当前未实现，留作 TODO） |
