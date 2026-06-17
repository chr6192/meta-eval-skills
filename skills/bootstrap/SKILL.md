---
name: bootstrap
description: >
  当用户什么都没有（没有 trace、没有标签、没有评测集），或刚跑完 agent-triage
  拿到一组 failure_modes 但还缺 principles / 评测集 / 标签，想搭 v0 评测时
  使用。支持三种推导模式（由 meta-eval 入口在 eval-design.md > derivation_strategy
  里写定，本 skill 读取并 dispatch）：(a) hypothesis-only —— 凭先验起草 +
  规则验证；(b) data-induced —— 从用户提供的 evaluator-side 元数据
  （per-input checklist / rubric / 评测线索语料）通过 TF-IDF 聚类涌现候选；
  (c) hybrid —— 先 hypothesis 起 baseline 再 data 补遗漏并交叉验证。三种
  起点：产品规格 / agent_triage.failure_modes / prompt_regression.axes。
  起草 3-5 条候选 principle → 合成 30-100 条评测输入 → 跑 v0 judge（全部
  标 calibrated:false）→ 产出 "攒 50 条人工标签 → 走 distill" 的 roadmap。
  写入 eval-design.md 的 principles 命名空间和本次 runs/ 报告。
---

# Bootstrap

**你什么都没有，我帮你今天就立一个 v0 + 给你一条攒到"可校准"的路线。**本 skill 不承诺快 —— 它承诺"鸡生蛋"不是障碍。v0 起步 30-60 分钟，攒 50 条人工标签再切 `distill` 做正式校准（1-3 周真实使用）。

**dispatcher 性质**：本 skill 自己**不决定** principle 用 hypothesis 还是 data-induced 起草，它读 `eval-design.md > derivation_strategy.mode`按 §"Step 2: dispatcher" 走对应分支。如果 `derivation_strategy:`缺失，**默认 hypothesis-only** 并打印一行警告 "未指定 derivation_strategy，按默认 hypothesis-only 进行；若数据稠密建议 meta-eval 重新决策"。

## 触发场景

- meta-eval 路由：用户回答"什么都没有"被推到这里
- agent-triage 跑完：把 `agent_triage.failure_modes` 消化为候选 principle
- prompt-regression 跑完想把 `prompt_regression.axes` 固化为 principle
- 用户自己装（例如做一个全新产品的评测）

## 前置条件

读 `eval-design.md`（如果存在）front-matter：
- 如果 `principles` 已有条目 → 不适合装本 skill，建议改装 `distill` 或 `calibrate`
- 如果没有 `eval-design.md` → 用 template 初始化

## 自动流程

### Step 1: 选择起点

按优先级识别：

1. **eval-design.md 已有 `agent_triage.failure_modes`** → 跳过访谈，直接把每条 failure_mode 作为一条负向 principle 的草案（criterion = "避免 <failure_mode>"；fail = failure_mode 的描述；pass = 该次 run 没发生此 failure mode）。进入 Step 3。
2. **eval-design.md 已有 `prompt_regression.axes`** → 把每条 axis 转成一条 principle 草案（criterion = axis description；pass/fail 边界让用户在 Step 3 裁剪）。进入 Step 3。
3. **都没有** → 让用户提供产品规格 / 设计文档 / 使用场景示例 / 目标用户画像；或做一次性访谈（**合并成一个 prompt 让用户一口气回答**，不逐条问）：

   ```
   请简要描述（一次回答，不用分条）：
   - 这个系统是给谁用的？
   - 3 个理想输出是什么样
   - 3 个不可接受的输出
   - 用户最担心的失败
   - 有哪些 "绝对不能做" 的硬红线
   ```

一页摘要落 `runs/bootstrap/<ts>/spec-summary.md`。

### Step 2: dispatcher —— 按 derivation_strategy 选起草路径

读 `eval-design.md > derivation_strategy.mode`：

#### Step 2a: hypothesis-only 模式

从起点（failure_modes / axes / 规格摘要）起草候选 principle，**目标数量≤ Miller 7±2**（来源：Miller 7±2 工作记忆上限 + Cohen's kappa 在 ≥7 类上的实证下降；这是**人类标注员认知约束，不是算法选择**——即使数据涌现 12 条也只能稳定标 ≤7 条，超过应拆成多个子评测）。每条：
- 一个二元判定（pass/fail）—— 来源：实证 kappa 在 Likert 5/7 点上低于二元 1.5-2 倍，简化判定换标注一致性
- 两个标注员会达成一致的边界
- 起草来源（`source: promoted-from-failure-mode` / `promoted-from-axis` / `hypothesis-drafted`）

把每条起草的数字写入 `eval-design.md > numeric_thresholds.principle_count`：
```yaml
principle_count:
  value: 5
  source: "drafted by hypothesis from product spec; capped by Miller 7±2"
  cognitive_constraint: "Miller 7±2"
```

如果用户**有数据**（即使 derivation_strategy 选了 hypothesis-only，例如强先验场景），起草后可选地用规则 / 关键词在数据上验证 row coverage：
- **判定阈值**（不是写死 30%）：用以下任一方式数据驱动地决定**显著覆盖**：
  - **基线对比法**（推荐）：随机基线 = 用 corpus 平均关键词命中率倒推
    的"假设无信号"覆盖率；命中显著 > 基线（默认 1.5×）→ validated
  - **分布分位法**：跑所有候选 hypothesis 的 row coverage 排序，取 P25
    作为低警戒线、P50 作为达标线
  - 写死的 0.30 仅作为**没有 corpus 时的 fallback**，写到
    `numeric_thresholds.hypothesis_validation_threshold` 时必须标
    `needs_review: true`
- 命中显著 → `source: hypothesis-validated`，记 `hypothesis_validated_run`
- 命中不显著 → 警告"先验在数据上 row coverage 低，考虑切 hybrid"
- 数据完全不存在 → `source: hypothesis-drafted`（未经验证）

#### Step 2b: data-induced 模式

需要用户提供 ≥30 条 evaluator-side 元数据语料（per-input checklist / rubric / 任务描述 / 已有评测维度文档）。下限 **30** 来源：聚类需要每簇≥10 样本才稳定 + Miller 上限 ~7 条 principle = ~70 条以上才可能在所有簇上稳；30 是给"prior 强 + corpus 极小"场景的 fallback 下限，应改为"corpus 大小允许的稀疏程度"判断。

跑 `scripts/induce_principles.py`（脚本本身的 numeric thresholds discipline 见脚本 docstring）：

```bash
python scripts/induce_principles.py \
  --corpus <path-to-jsonl-or-textfile> \
  --field <field-name>             # 如 checklist
  --run-dir runs/bootstrap/<ts>/induce/
  # 默认 --k auto + --min-cluster auto；不要写死 --k 8 除非要复现实验
```

脚本输出：
- `clusters.json`：每簇 size + top-N TF-IDF tokens + 3 个 exemplar items
  + `size_elbow.recommended_k_from_elbow` + `miller_capped_k`
- `cluster-summary.md`：人类读的总结，**含 size 分布 ASCII 直方图 + elbow 推荐 k**，让用户基于实测分布而非 SKILL 里写的 "3-5 条" 决定保留几条

把脚本输出的实测值写入 `eval-design.md > numeric_thresholds`：
```yaml
cluster_k:
  value: 5                   # = miller_capped_k from cluster-summary.md
  source: "auto via size elbow on k_max=15 (induce_run: ...)"
min_cluster_size:
  value: 116
  source: "auto = corpus_size 11667 × 1%"
```

呈给用户裁剪 → 候选 principle 数量 = `miller_capped_k`（不是 SKILL 写的"3-5 条"——后者只是 Miller 上限的下限近似，elbow 可能给 4 也可能给 7）。每条：
- `source: data-induced`
- `induce_run: runs/bootstrap/<ts>/induce/`

#### Step 2c: hybrid 模式

依次执行：
1. **Step 2a hypothesis 起草**：得到 H = {h1, h2, ..., hN} 候选
2. **在数据上验证 H**：跑规则 / 关键词扫描，得到每条 hi 的 row coverage 与未匹配样本集 U
3. **在 U 上跑 Step 2b data-induced**：从未匹配样本（即 hypothesis 漏的）涌现额外候选 D = {d1, d2, ...}
4. **交叉验证矩阵**：对每个 hi 看是否被 D 中某个 dj 覆盖（关键词重叠 / exemplar 重合）
5. **标 source**（注意"显著"的判定见 Step 2a；不是写死 0.30）：
   - hi 在数据上**显著覆盖** **且** 被 D 覆盖 → `hybrid-promoted`
     （两条路径互证，最高可信）
   - hi 在数据上**显著覆盖** **但** D 没涌现对应簇 → `hypothesis-validated`
     （数据不反驳但 data-driven 没单独发现，先验保留）
   - hi 在数据上**不显著** **且** D 没对应簇 → 标黄，建议删
     （先验和数据都不支持）
   - dj 在 H 中无对应 hi → `data-induced`（先验遗漏，提交给 Step 3 让用户
     决定是否补充）
6. 最终候选集 = `hybrid-promoted` ∪ `hypothesis-validated` ∪ 用户在 Step 3 裁剪后保留的 `data-induced`

输出：
- `runs/bootstrap/<ts>/hypothesis-validation/`：H 的 row coverage 报告
- `runs/bootstrap/<ts>/induce/`：D 的聚类结果
- `runs/bootstrap/<ts>/cross-validation.md`：H vs D 交叉验证矩阵

### Step 3 【唯一 confirmation】

呈给用户（hybrid 模式时显示交叉验证矩阵；其他模式只显示候选）：

```
[derivation_strategy: hybrid]

基于先验起草 + 数据归纳交叉验证，候选 principle：

[hybrid-promoted] 1. <principle 1>          row coverage 88.2% + 数据涌现匹配
   pass: <具体通过条件>
   fail: <具体失败条件>

[hypothesis-validated] 2. <principle 2>     row coverage 70.0% + 数据未单独涌现
   ...

[data-induced] 5. <principle 5>             先验未起草；数据涌现 size=180 簇
   原型关键词: ["multilingual", "translation", "non-english"]
   exemplar: "Does the response respect the user's language?"

你想：
  (a) 全部保留
  (b) 删 / 合并 / 加某条
  (c) 改某条的 pass/fail 边界
  (d) 把某条 [data-induced] 升为正式 principle / 弃掉

(hypothesis-only / data-induced 单一模式时，仅显示对应来源的候选，不展示
矩阵)
```

等用户敲定。

### Step 4: 合成评测集（30-100 条）

合成评测输入的标准做法：
- 3-5 个不同生成 prompt（多样性关键，避免同一模板反复产出相似输入）
- 分层：60% 常见 / 30% 边界 / 10% 对抗
- 只生成输入；标签必须来自真实系统输出 + 人工判断（通用规则见 meta-eval 反模式"LLM 既合成输入又生成标签"）
- 默认 50 条，用户可调到 30-100

输入写 `runs/bootstrap/<ts>/synthetic-inputs.jsonl`。

### Step 5: 生成 v0 judge（每条 principle 一个）

为每条 principle 定制一个 principle-judge prompt（标准模式）：
- 写入 `graders/<principle_slug>.prompt.md`
- 默认 `{critique, result}` 输出格式（先推理后判决）

所有 judge 在顶层 `calibration.per_judge[]` 里标 `calibrated: false`，因为还没有标签。**校准状态不写进 `principles[]` 里**——那里只放 criterion / pass / fail / source / grader。

### Step 6: 跑 v0（可选即时跑，或等用户接入真实系统）

- 如果用户有"系统"（哪怕是一个 API endpoint 或命令行），用`../meta-eval/scripts/judge_runner.py` 的 `run_batch()` 让它对合成输入生成输出，保存到 `runs/bootstrap/<ts>/v0-outputs.jsonl`
- 再用 `run_batch()` 对每条输出跑所有 judge，每条 principle 一个`runs/bootstrap/<ts>/verdicts-<principle>.jsonl`
- stdout 只看到摘要（n / errors / pass_rate）

### Step 7: 写 eval-design.md

在 front-matter 写入：

```yaml
principles:
  - id: <slug>
    criterion: "<原则在查什么>"
    pass: "<通过条件>"
    fail: "<失败条件>"
    # 严格按 Step 2 dispatcher 给出的来源标，不要乱标 distilled-from-labels
    source: hypothesis-drafted | hypothesis-validated | data-induced | hybrid-promoted | promoted-from-failure-mode | promoted-from-axis
    induce_run: runs/bootstrap/<ts>/induce/                    # 仅 data-induced / hybrid-promoted 填
    hypothesis_validated_run: runs/bootstrap/<ts>/hypothesis-validation/  # 仅 hypothesis-validated / hybrid-promoted 填
    grader:
      type: judge
      path: graders/<slug>.prompt.md

# 校准状态的唯一权威来源 —— bootstrap 这里全部标 false，等 calibrate 翻 true
calibration:
  per_judge:
    - target: <slug>
      kind: principle
      tpr: null
      tnr: null
      n_dev: 0
      n_test: 0
      calibrated: false
      label_source: null
      notes: "v0 bootstrap，需要攒 50 条人工标签再走 calibrate"

deliverables:
  - type: runbook
    path: dist/bootstrap-roadmap.md
    acceptance: "目标标签量 50 + 每轮人工复核步骤 + 切换 distill 的具体指令"
    status: planned

next_skills_suggested:
  - skill: judge-bundle
    reason: "若想立刻把 v0 graders 发给团队预览，装 judge-bundle 选 (b) 全打模式（未校准项会自动加 low_confidence 警告）；bootstrap 自己不打 bundle，统一交给 judge-bundle"
  - skill: distill
    reason: "攒到 50 条人工标签后，从标签蒸馏 principle 并升级为正式 grader"
  - skill: calibrate
    reason: "distill 后跑 TPR/TNR 校准把 calibrated 翻成 true"

history:
  - at: <ISO>
    by: bootstrap
    change: "从 <起点> 起草 5 条 principle，合成 50 条评测集，跑 v0 verdict"
    run_dir: runs/bootstrap/<ts>/
```

Body 追加 "Bootstrap 推导" 节：规格来源、失败模式访谈摘要、用户裁剪痕迹。

### Step 8: 写 dist/ 交付物（仅 roadmap）

- `dist/bootstrap-roadmap.md` 装自举路线图：
  - 目标：攒到 50 条（25 pass + 25 fail）人工标签
  - 每轮步骤：用户运行系统 → 过每条输出 → judge 裁定 + 分析一起呈给人 →
    人确认 / 推翻 → 保存为真实标签到 `labels/<principle>.jsonl`
  - 达到阈值后：装 `distill` 并按其 SKILL.md 第 1 步开始

> **不要自己打 v0 bundle**。bootstrap 跑完只产 `graders/` + roadmap，不产 `dist/v0-uncalibrated-bundle/`。如果用户想立刻把 v0 graders 发给团队预览，让他装 `judge-bundle` skill 选 (b) "全打，未校准的加 low_confidence" 模式 —— 这套封装机制和 README 模板由 judge-bundle 统一维护，bootstrap 自己造一份只会让两套格式漂移。

### Step 9: 写 runs/bootstrap/<ts>/report.md

一次性快照：起草了哪 5 条 principle、合成集分层统计、v0 跑了哪些样本、judge verdict 分布。`promotions_to_design:` 列出 principles 条目（已经 promote 到 design）。

## 产出清单

| 文件 | 内容 |
|---|---|
| `eval-design.md` | `principles:` 命名空间（全部 calibrated:false）+ 推导叙事 |
| `dist/bootstrap-roadmap.md` | 攒标签 + 切 distill 的路线图 |
| `graders/<principle>.prompt.md` | 每条 principle 的 v0 judge |
| `runs/bootstrap/<ts>/` | 过程产物（访谈摘要、合成集、v0 verdict） |

**v0 bundle 由 `judge-bundle` skill 统一产出**（如果需要的话），bootstrap 不再造自己的 `dist/v0-uncalibrated-bundle/`。

## 关键反模式

- **不读 `derivation_strategy:` 就直接走 hypothesis 起草**。dispatcher 义务是 dispatch；偷偷默认会把 hypothesis 偏置当作"中性默认"。即使字段缺失也要打印警告再走默认。
- **把 hypothesis 起草的 principle 标成 `distilled-from-labels`**。后者是 distill 从 ≥50 人工标签蒸馏的产物；hypothesis 起草未经验证 → 标`hypothesis-drafted`；经规则验证 → `hypothesis-validated`。乱标会让 calibrate / judge-bundle 误判可信度。
- **hybrid 模式下不展示交叉验证矩阵**。用户得知道哪些是双轨互证、哪些只单边支持，才能在 Step 3 做有信息的裁剪。
- **data-induced 模式下让 LLM 既归纳 principle 又生成 judge 边界**。归纳是从已有评测语料涌现（合规）；但 pass/fail 边界要么由用户敲，要么经规则验证，不能让同一个 LLM 在同一次 prompt 里两件事一起做。
- **跳过产品规格直接问"我们应该评估什么"**。没有产品落地，起草的 principle 会飘到"通用好坏"。
- **起步就 ≥9 条 principle**（**认知约束**，来源：Miller 7±2 工作记忆 + Cohen's kappa 在 ≥7 类下急剧下降）。还不知道哪些重要，由 induce 的 size elbow 推荐 + Miller 上限自动 cap；超过 9 条建议拆为多个子评测，不要硬在一个 principles[] 里挤。**不要写死"3-5 条"**——下限来自数据分布，上限来自认知约束，两者交集是动态范围。
- **把"起步 3-5 条"当成不可改的硬下限**。下限取决于 corpus 实测的 size elbow（可能是 4，也可能是 6）；SKILL 里的"3-5"是历史经验近似，应让位于 induce_run 的 `miller_capped_k` 实测值。
- **把 row coverage = 30% 当成 hypothesis 验证的固定阈值**。30% 是 fallback；正解是相对基线（corpus 平均 hit / |principles|）的显著倍数，或全候选 hypothesis 覆盖率分布的 P25/P50。固定 0.30 写到`numeric_thresholds.hypothesis_validation_threshold` 时必须标`needs_review: true`。
- **未在顶层 `calibration.per_judge[]` 标 `calibrated: false` 就部署 v0 judge**。等于把模糊判决当成硬数据用。校准状态只在那一处存，不写进`principles[]` 里（避免双来源不同步）。
- **把每轮人工复核产生的标签写进 `dist/`**。标签属于过程产物，落`labels/`（长期资产）或 `runs/`（一次性）。`dist/` 只装最终交付。
- **bootstrap 自己打 v0 bundle**。bundle 封装统一交给 `judge-bundle`，避免两套格式漂移；bootstrap 只产 graders + roadmap。

（通用反模式如"LLM 合成输入 + 生成标签"见 meta-eval/SKILL.md。）

## 实证参考

冷启动的标准模式来自 Hamel Husain 的 `evals-skills` 和 Anthropic 的 Bloom 安全研究。详见 [`docs/meta-eval-research-report.md`](../../../docs/meta-eval-research-report.md) §evals-skills。
