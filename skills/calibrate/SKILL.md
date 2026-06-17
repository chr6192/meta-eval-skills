---
name: calibrate
description: >
  当 eval-design.md 里已有 principles / axes / rag_layers + 对应 grader +
  人工标签时使用，用来测量并把每个 judge 的 TPR / TNR 提升到可用阈值
  （默认 ≥0.8），从而把顶层 calibration.per_judge[].calibrated 翻成 true。
  自动在 dev split 上跑 judge、算混淆矩阵、当 stakes >= production 时做
  Rogan-Gladen 校正、bootstrap 95% CI，若达标在 test split 做一次性确认；
  不达标给出分歧样本 + 迭代建议。支持 dynamic-rubric 类 judge（用行为
  一致性代替 TPR/TNR）。写入 eval-design.md 的 calibration 命名空间。
  上游通常是 distill / bootstrap；下游通常是 judge-bundle。
---

# Calibrate

**你已有 judge 和标签，我测它们准不准，并告诉你怎么从"未校准"翻到"可上线"。** 本 skill 是 meta-eval 的硬核质控环节 —— 未校准的 judge 等于盲打，有了 TPR/TNR 和 Rogan-Gladen 校正才能变成可信的评测。

## 触发场景

- `distill` 或 `bootstrap` 跑完后的天然下一步
- 用户已有成熟 judge + 新标注数据，想重校准

## 前置条件

读 `eval-design.md` front-matter：
- 必须有 `principles:` 列表（每条含 grader.path）
- 必须有 `labels/` 目录或 `runs/distill/<ts>/splits.json` 指向的 split
- 若某条 principle 已 `calibrated: true` 且 n_test > 0，默认跳过；用 `--recalibrate <id>` 强制重跑

## 自动流程

### Step 1: 加载 splits + 完整性检查 + 识别 judge 类型

- 读 train/dev/test split（从 splits.json 或 labels/ 分层抽）
- 对每条 target（principle / axis / rag_layer）检查 dev 集规模：
  - 每类（pass/fail）< 10 条：警告 "低置信度校准"，在
    `calibration.per_judge[].notes` 标记 `low_confidence`
  - 每类 < 5 条：拒跑，要求补标
- 识别 grader.type：
  - `judge` / `rule` / `pairwise` / `executable` → 走下面 Step 2-10
    的标准 TPR/TNR 流程
  - `dynamic-rubric` → 切换到 §"dynamic-rubric 校准" 子流程（见本 SKILL
    最后）；**不能按 principle-judge 方式算 TPR/TNR**——rubric 是
    per-task 变化的，固定 pass/fail 标签需要先校 information-isolation
    才能解释主指标。前置：dynamic-rubric Phase A 已用 `strict-isolation`
    跑完，存在 `runs/dynamic-rubric/<ts>/` 三件套（rubrics-index /
    derive-meta / per-task rubric files）
- 报告每条 target 的 dev / test 规模和 judge 类型

### Step 2: dev 集上跑 judge

两个脚手架二选一（按用户偏好）：
- `./scripts/calibrate.py --demo` —— 校准专用入口，自带 30 条 mock 数据和 mock judge，可零配置跑通；用户改 `judge_fn` 接真模型后即可用于 dev / test 集
- `../meta-eval/scripts/judge_runner.py` —— 全 repo 共用的批量 judge 骨架（`run_batch` + `tpr_tnr` + `bootstrap_ci`），适合直接组合到自定义校准脚本里

输出 `runs/calibrate/<ts>/verdicts-dev.jsonl`（`run_batch` 写法）或`runs/calibrate/<ts>/calibration_dev.json`（`calibrate.py` 写法）。

**批量子任务的硬规则**：脚本只往 stdout 打摘要（总数 / TPR / TNR / n），把每条样本的 verdict 写文件。不要让 orchestrator（对话里的 Claude）把几百条原始 verdict 塞进上下文 —— 窄输入窄输出的子任务在文件里跑，不在对话里跑。两个脚手架都已遵守这条规则。

### Step 3: 算混淆矩阵 + TPR / TNR

- TP / FP / FN / TN 逐条算
- TPR = TP / (TP + FN)（正类召回）
- TNR = TN / (TN + FP)（负类召回）
- 准确率、F1 作为参考指标

### Step 3b: 分层难度诊断（进步假象防护）

聚合 TPR/TNR 可能虚高——文献实证表明 judge 在"能力相近 / 质量相似"的边界样本上可靠性显著下降（EMNLP 2025 "Progress Illusion"），而标准校准只用能力差距大的样本。因此在 dev 集上自动按难度分层报告：

- 若 dev 数据含 `difficulty` 字段（`easy` / `boundary` / `hard`），自动按该字段分桶报告 per-stratum TPR/TNR
- 若无 `difficulty` 字段，可用 `--stratify <field>` 指定其他分组键（如 `domain` / `task_type`）
- 分层报告写入 `calibration_<split>.json` 的 `stratified` 字段

**诊断规则**：如果某 stratum 的 TPR 或 TNR < 0.6，在 report 中标记 `⚠ near-random`。即使聚合达标，如果 boundary 层近随机，不应翻 `calibrated: true`——该 judge 只能区分"明显好/坏"的样本，对真正需要判别的边界情况无效。

来源：Li et al. 2025 (EMNLP) "Progress Illusion in LLM-as-Judge"; Tan et al. 2025 (ICLR) JudgeBench。属类 C 认知/方法论约束。

### Step 4: Bootstrap 95% CI

- 对 dev 样本做 1000 次 resample，每次重算 **accuracy**
- 报告 accuracy 95% CI（默认 percentile method）
- 用 `judge_runner.bootstrap_ci(samples, metric_fn)` —— 它是泛型的，metric_fn 直接传 `lambda vs: tpr_tnr(vs)['tpr']` 就能给 TPR 算 CI，传别的 lambda 也能给 TNR / accuracy / 任意标量算 CI

### Step 5: Rogan-Gladen 校正（若顶层 stakes ∈ {production, regulated}）

读 `eval-design.md` front-matter 顶层 `stakes` 字段（默认 `low`）：
- `low`：跳过本步骤，只报原始 judge pass rate
- `production` / `regulated`：用 TPR/TNR 把"judge 测得的 pass 率"还原到"真实 pass 率"：
  ```
  true_rate = (observed_rate - (1 - TNR)) / (TPR - (1 - TNR))
  ```
  写入 `calibration.rogan_gladen_used: true`。

如果 stakes 字段不存在或值不认识，默认当 `low` 处理并在 run report 里提示"未设 stakes，未做 Rogan-Gladen，请确认是否需要"。

### Step 6 【唯一 confirmation】

呈给用户每条 principle 的结果：

```
校准完成。4 条 principle 的 dev 集结果：

principle           TPR     TNR     n_dev  accuracy 95% CI
==========================================================
factuality          0.92    0.88    90     [0.85, 0.94]     ✓ 达标
tone_consistency    0.85    0.81    90     [0.76, 0.90]     ✓ 达标
no_hallucination    0.74    0.91    90     [0.78, 0.89]     ✗ TPR 不达标
no_over_apology     0.95    0.79    90     [0.82, 0.92]     ✗ TNR 不达标（边缘）

达标阈值: TPR ≥ 0.8 且 TNR ≥ 0.8 (可在 eval-design.md 调)

不达标的两条：你想
  (a) 迭代 judge prompt（我给出分歧样本你看）
  (b) 接受当前精度，记在 low_confidence 字段里上线
  (c) 只在达标的两条上做 test 集确认
```

等用户决定。

### Step 7 (可选): 迭代分歧样本

若用户选 (a)：
- 导出每条不达标 principle 的 FP / FN 样本到`runs/calibrate/<ts>/disagreements-<principle>.jsonl`
- 展示 top 5 FN + top 5 FP（含 judge critique）给用户分析
- 用户改 judge prompt / 细化 pass-fail 边界 → 回 Step 2 重跑 dev

### Step 8: Test 集一次性确认

对达标（含用户 Step 7 迭代后达标）的 principle：
- 在 test split 跑一次（不能用 test 做任何调整 —— 数据泄漏）
- 如果 test TPR/TNR 比 dev 掉 ≥10%：警告 "过拟合 dev"，建议扩大标签重来；否则 test 数据锁定为最终报告

### Step 9: 写 eval-design.md

```yaml
# upsert 规则：per_judge 按 target id 覆盖；未出现的 id 保留原状
calibration:
  per_judge:
    - target: factuality
      kind: principle
      tpr: 0.91       # test 集上
      tnr: 0.87
      n_dev: 90
      n_test: 80
      calibrated: true
      label_source: "human-200 from labels/2026-04-XX (split 15/45/40)"
      notes: null
    - target: no_hallucination
      kind: principle
      tpr: 0.74
      tnr: 0.91
      n_dev: 90
      n_test: 0       # test 未跑，因为 dev 不达标
      calibrated: false
      label_source: "..."
      notes: "TPR 不达标；需补标或改 judge prompt"
  rogan_gladen_used: true    # 仅当 stakes >= production 且达标后启用

next_skills_suggested:
  - skill: judge-bundle
    reason: "把达标的 graders 打包成可分发 bundle"
  - skill: distill
    reason: "如果有 principle 未达标且想补标重蒸，回到 distill"

history:
  - at: <ISO>
    by: calibrate
    change: "校准 4 条 principle；2 条翻 calibrated:true，2 条留 false 等迭代"
    run_dir: runs/calibrate/<ts>/
```

Body 追加 "Calibrate 结果" 节：每条 principle 的完整混淆矩阵 + CI +用户迭代路径。

### Step 10: 写 runs/calibrate/<ts>/report.md

详细数据：
- 每条 principle 的混淆矩阵
- bootstrap CI 分布
- 分歧样本清单（FP/FN）
- 若做了迭代：记录每轮迭代的 TPR/TNR 变化
- Rogan-Gladen 校正因子

## 产出清单

| 文件 | 内容 |
|---|---|
| `eval-design.md` | 顶层 `calibration.per_judge[]` 更新（upsert 按 target id） |
| `runs/calibrate/<ts>/report.md` | 本次校准详细报告 |
| `runs/calibrate/<ts>/verdicts-dev.jsonl` | dev 集原始 judge verdict |
| `runs/calibrate/<ts>/verdicts-test.jsonl` | test 集原始 judge verdict |
| `runs/calibrate/<ts>/disagreements-*.jsonl` | 分歧样本（用于迭代） |

脚手架两份：
- `./scripts/calibrate.py` —— 本 skill 的零配置入口，`--demo` 模式跑通后改 `judge_fn` 即用
- `../meta-eval/scripts/judge_runner.py` —— 全 repo 共享的批量 judge 原语（`run_batch` / `swap_aggregate` / `tpr_tnr` / `bootstrap_ci`），也是 prompt-regression / rag-quality / redteam / bootstrap 的统一骨架

## 关键反模式

- **在 test 集上做任何 judge prompt 调整**。数据泄漏。test 只跑一次。
- **dev 规模 < 每类 10 条就宣称校准达标**。样本不足，CI 宽到等于没说。
- **忽略 Rogan-Gladen**。生产场景下"judge 测得 80% pass"不等于"真实 80% pass"——必须用 TPR/TNR 反推真实率。
- **用 LLM 生成标签给 calibrate 用**。ground truth 必须是人类判断。
- **不标 `calibrated: false`**。未校准的 judge 不能假装可上线，必须在 `calibration.calibrated` 显式为 false，下游（judge-bundle 等）读到会拒用。
- **聚合 TPR/TNR 达标就翻 calibrated:true，不看分层**。如果 boundary 层 TPR 或 TNR < 0.6（near-random），judge 只能区分"明显好坏"，对用户实际需要判别的边界样本无效——这是"进步假象"（来源：EMNLP 2025）。翻标前必须确认最弱 stratum 不低于 0.6。
- **并行跑多条 principle 的 calibrate 时共用 judge client 未做限流**。批量跑用 `concurrent.futures` + 信号量控并发，并在 stdout 只打摘要。计划 retry / 限流时读 API 文档的 rate limit 数值。
- **对 dynamic-rubric judge 按 principle-judge 方式校准**。rubric 是 per-task 变化的，固定 pass/fail 人工标签没法直接对齐；务必先验 information-isolation。详见 §"dynamic-rubric 校准"子流程。
- **没跑过 dynamic-rubric Phase A（strict-isolation）就来校准 dynamic-rubric judge**。子流程读 `derive-meta.json` 验隔离状态；缺文件直接拒跑——这是设计护栏不是 bug。

## dynamic-rubric 校准子流程

当某个 target 的 `grader.type == dynamic-rubric` 时，Step 2-10 的标准 TPR/TNR 流程不适用，改用**信息隔离 + 行为一致性**四指标。前置：dynamic-rubric skill 已经按 `strict-isolation` 模式跑过 Phase A，`runs/dynamic-rubric/<ts>/` 下应有 `rubrics-index.jsonl` / `rubrics/<task_id>.json` / `derive-meta.json`；calibrate 直接消费它们。

1. **information-isolation**（强前提，dynamic-rubric 重写后的核心护栏；不达标拒标 calibrated:true）：
   - 验 `derive-meta.json.isolation_mode == strict`
   - 验 `derive_rubrics.py` 的静态扫描没有命中（n_isolation_violation == 0）
   - 验 Phase B verdict 中 `isolation_violation: false` 占比 ≥ 0.99
     （来源：strict 模式下绝大多数 grader 不应试图改 rubric；偶发 ≤1%
     可归为 LLM 噪声）
   - 任一条不达标 → 子流程拒跑，要求先回 dynamic-rubric 修 derive prompt。
2. **rubric-overall-agreement**（与人工 ground-truth 对齐 TPR/TNR）：在 dev 集上，对每条样本跑 Phase B grader 得到 overall pass/fail；和人工 pass/fail 对齐做 TPR/TNR（和普通 judge 一样）。这条仍能算，是主指标，沿用顶层 `calibration_target_tpr_tnr`（默认 ≥0.8）。
3. **derive-stage-stability**（rubric 推导稳定性，**仅 input-only 上下文测**）：抽 dev 子集（建议 n≥20，来源：cognitive constraint，下限同 Phase A 抽样预览）对**同一 input** 跑 Phase A derive 三次，比较 rubric criterion 集合的 Jaccard 重合率：
   - stability = mean(Jaccard(rubric_run_i, rubric_run_j) for i<j)
   - 达标线：stability ≥ 0.7（fallback 经验值；needs_review:true，
     未来应改为相对随机 baseline 的显著倍数）
   - 不达标 → derive meta-prompt 太松，回 dynamic-rubric 改模板
   - 注意：测的是 derive 阶段（仅看 input），与旧式 single-CoT 测的
     "整次评分一致性"含义不同——前者更纯净，更能定位问题。
4. **rubric-sanity**（人工复核 rubric 本身是否合理，不是评分对错）：抽 ≤10 条 dev 样本（来源：cognitive constraint，人工 sanity 复核常用样本数；与 distill 的"30 条精读"做了职责切分）让人工复核"LLM 推导的 rubric 本身合理吗"。sanity-pass-rate ≥ 0.8 才算过（来源：convention from Anthropic eval skills）。

写入：
```yaml
calibration:
  per_judge:
    - target: <slug>
      kind: axis              # 或 principle / rag_layer
      tpr: 0.85               # 来自 rubric-overall-agreement (主指标)
      tnr: 0.82
      n_dev: 60
      calibrated: true
      label_source: "human-60"
      notes: |
        dynamic-rubric strict-isolation;
        information_isolation: pass (n_violation=0);
        rubric_stability: 0.87 (n=20 Phase A re-runs);
        rubric_sanity: 0.90 (n=10 human review)
```

四条都达标才能翻 `calibrated: true`。`notes` 字段里务必带四个指标状态，下游 judge-bundle 等会读。

**反模式（dynamic-rubric 校准特有）**：

- **跳过 information-isolation 直接看 TPR/TNR**。如果 derive 阶段没隔离，TPR/TNR 看似漂亮（rubric 自圆其说），上线后换数据源立刻塌方。
- **把"整次评分跑 3 次的一致性"当 stability 指标**。这是旧式 single-CoT 的测法，混淆了 derive 噪声与 grade 噪声。重写后 stability **只测 Phase A 的 derive 输出**，与 grade 阶段无关。
- **从 dev 集里抽 rubric 评分作为 stability 测试**。stability 必须在与最终 grade **同分布**的 input 上跑（因此从 dev split 抽是 OK 的），但务必只跑 Phase A，不要顺手把 grader 也跑了 —— 那是混淆指标。
