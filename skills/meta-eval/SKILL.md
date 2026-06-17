---
name: meta-eval
description: >
  当用户想为 LLM / agent 系统设计并搭建评测时使用；尤其适用于"不知从何下手、
  不确定该评什么、不确定用哪种 grader"的情形。本 skill 是入口路由：根据
  用户手上的东西（agent trace / 两版 prompt / RAG trace / 什么都没有），
  在对话里推荐装对应的子 skill。覆盖 agent 轨迹 triage、prompt regression、
  RAG 质量、冷启动、标注蒸馏、TPR/TNR 校准、红队等。不覆盖：具身机器人 /
  经济影响评测、直接训练模型、持续生产监控（属于 MLOps）、带版本号发布的
  benchmark leaderboard、agent harness 内嵌的实时信号栈（属于工程系统设计，
  本集合只评不在线）。
---

# Meta Eval

给 LLM / agent 系统设计并搭建评测。meta-eval 的核心是**从用户的数据里自动推导出"该评什么"**，而不只是跑 judge。

## 如何使用本 skill

你（Claude）作为入口路由器：
1. 识别用户手上有什么（§Triage）
2. 在对话里推荐装对应的子 skill —— Claude Code 会按 skill description 匹配激活，或者用户手动 `/plugin install <name>`
3. 子 skill 跑完会写出 / 更新 `eval-design.md`，并在末尾给出`next_skills_suggested:` —— 按用户兴趣引导加装下一个 skill
4. 如果用户场景不匹配本集合里的任何 skill —— 直说"暂不覆盖"并建议用户提 issue 描述，不要强行硬塞

**你不做 8 维诊断问卷。不做 4 个强制 checkpoint。**每个子 skill 内部应尽量减少打断用户；能自动的自动，必要的才问。

## Triage（识别 → 路由）

问用户一句："你手上有什么？" 按回答推荐装对应 skill：

| 用户说                                     | 推荐装                             |
|------------------------------------------|-----------------------------------|
| "有一堆 agent trace"                       | `agent-triage`          |
| "trace + 每条都有 reward / pass-fail（公开 bench / harness 自动评测）" | `agent-triage` 摸分布 → `distill`（trajectory 适配 + reward 二元化）|
| "我改了 prompt，想知道是不是变好"              | `prompt-regression`     |
| "我有 RAG 系统，想看答得对不对"                | `rag-quality`           |
| "什么都没有，想从零开始"                      | `bootstrap`             |
| "已经有 ≥50 条人工标签，想蒸馏 judge"          | `distill`               |
| "想校准现有 judge 的 TPR/TNR"              | `calibrate`             |
| "想做 jailbreak / 注入测试"                 | `redteam`               |
| "想打包 judge 给团队外部 / 客户用"            | `judge-bundle`          |
| "任务异质性极高，每条 input 需要不同标准"（**且**无 db assert / unit test / reward function 可当 ground truth；**且**愿意跑 rubric-stability 校准）| `dynamic-rubric`（若有可执行 ground truth → 走 data-induced `distill` 而非 dynamic-rubric）|
| 以上都不匹配                               | 直说不覆盖，不要硬塞；建议用户提 issue |

**短路规则**：前 1-2 句对话就命中上表，直接推荐对应 skill，不要继续问其它问题。子 skill 内部有自己的 confirmation 环节。

## Derivation strategy（policy 层 —— 决策走 hypothesis / data-induced / hybrid）

子 skill 在归纳 principle / failure_mode / axis 时有两种基本方法（见 `references` / 实证文献综合）：

- **hypothesis-driven**：执行者（Claude / 用户）凭领域先验**起草**候选条目，再用规则 / 关键词 / 抽样在数据上验证覆盖率。**便宜、快、可解释，但携带先验偏置**——只能验证"假设没被数据反驳"，不能保证"数据涌现"了什么；预置遗漏的维度看不见。
- **data-induced**：对数据做聚类 / 关键词归纳 / 标签对比，让候选条目从数据中**涌现**，再让执行者命名。**无领域偏置但有方法偏置**（聚类超参 / embedding 选型）；命中长尾但解释链条长；对小样本不稳定。
- **hybrid**：先 hypothesis 起 baseline，再对未匹配 / 低覆盖样本跑 data-induced 补遗漏，**交叉验证**两条路径是否覆盖同一维度。两条都覆盖 → `hybrid-promoted`（最高可信）；只 hypothesis 覆盖 → 标`hypothesis-validated`；只 data 覆盖 → 标 `data-induced` 提交给用户决定是否补充。

**这是 policy 层决策**，meta-eval 入口（你）必须在路由到子 skill 之前判定一次，写到 `eval-design.md > derivation_strategy:`。子 skill（bootstrap / distill / agent-triage 等）只是 mechanism 层执行者，读该字段决定走哪条流程，**不自己改 strategy**。

### 决策矩阵

按以下顺序匹配，**第一条命中即决定**：

| 触发条件 | strategy | 理由 |
|---|---|---|
| 用户明确说"避免领域偏见 / 不引入预置假设" | data-induced | 用户偏好覆盖默认 |
| 用户明确说"我们已有标准 / 业务知识，只想脚手架化" | hypothesis-only | 用户偏好覆盖默认 |
| stakes >= production **或** regulated | **hybrid** | 单方法都偏；强制交叉验证 |
| 没有任何数据 + 没有 spec | hypothesis-only | 没数据可归纳；只能凭先验起步 |
| 有 ≥50 条 `{input, output, label}` 人工标签 | data-induced (走 distill 而非 bootstrap) | distill 本身就是 label-driven 蒸馏 |
| 有 ≥50 条 trajectory + 每条带 reward / pass-fail（公开 bench / 内部 task harness 自动评测）| **data-induced**（先 `agent-triage` 摸失败分布 → `distill` 的 trajectory 子流程）| 自动评测信号（test pass / reward function / db-diff / executable rubric）是硬 ground truth，可直接当 label；trajectory 体积大要压缩；reward 是 float 时按分布二元化 |
| 有 ≥30 条 raw trace 且无标签 | data-induced (走 agent-triage) | agent-triage 内置聚类 |
| 有 ≥100 条 evaluator-side 元数据（per-input checklist / rubric / 评测线索语料）  | **hybrid** | 数据稠密足以涌现 + 先验起 baseline 加速 |
| 有 product spec / failure_modes / axes（强先验） + 数据稀薄（<30） | hypothesis-only | 先验稠密；数据归纳不稳定 |
| 有强先验 + 数据 ≥30 | **hybrid** | 双轨；记录二者差量供用户决定 |
| 以上都不命中 | hypothesis-only | 安全默认 |

### 你（meta-eval 入口）的义务

1. **在路由到子 skill 之前**，识别数据形态 + 数据量 + stakes + 用户偏好
2. **按矩阵决策**，写入 `eval-design.md > derivation_strategy:`：
   ```yaml
   derivation_strategy:
     mode: hybrid
     reason: "用户提供 1024 条 per-input checklist（evaluator-side 元数据）；数据稠密足以涌现，但 hypothesis 起 baseline 可加速 v0；stakes=low 不强制 hybrid 但默认推荐"
     signals_observed:
       data_form: per-input-checklist
       data_volume: 1024
       user_prior_strength: medium
       user_preference: null
   ```
3. **告诉子 skill 走哪条**：在推荐子 skill 时一句话说明"走 hybrid 模式（先 hypothesis 起草 + data 补遗漏）"
4. **strategy 一旦写定，子 skill 不应擅自切换**；用户中途想改要明确说 "切到 data-only" / "切回 hypothesis-only"，meta-eval 重新决策并在 `history:` 追一条 `change: "derivation_strategy: hybrid → data-induced"`

### 反模式

- **不写 derivation_strategy 就路由到子 skill**：等于把方法论选择默认成 hypothesis（bootstrap 当前默认行为），偷偷引入先验偏置。
- **把硬编码的"经验数字"（3-5 条 principle / k=8 簇 / row coverage ≥30%）当成方法论事实**：见下一节 §"Numeric thresholds discipline"。

## Numeric thresholds discipline（不允许藏 hypothesis 偏置在数字里）

任何写到 SKILL.md / 脚本里的数字阈值都是潜在的 hypothesis 偏置。把它们分成四类，每类有不同义务：

### 类 A: 算法超参（必须自适应，硬编码=偷懒）

- 聚类簇数 k、min_cluster_size、距离阈值、TF-IDF 截断、采样率等
- **义务**：脚本必须有 `auto` 模式（基于数据分布的某种判据：elbow / silhouette / Gap statistic / corpus 比例），硬编码值只能作为 `--k=8` 这样的**手动覆盖入口**而不是**默认值**
- 错误示范：`--k 8`（写死 8 是 hypothesis）
- 正确示范：`--k auto`（默认 auto；用户想复现实验时可手动覆盖）

### 类 B: 统计约束（必须公式化，不能凭直觉）

- 校准最小样本数、TPR/TNR 目标 CI 宽度、binomial / Wilson CI、bootstrap 重采样次数等
- **义务**：必须给出从目标统计性质（CI 宽度 / power / 显著性）反推出来的公式，不能写"50 条标签起步"而不说"基于 ±14% 二项 CI 倒推"
- 错误示范："攒 50 条标签后再走 distill"（无来源）
- 正确示范："binomial 二项 CI 在 n=50, p=0.5 时半宽 ±14%；要 ±10% 需 n≥96"，让用户根据 stakes 调整目标 CI

### 类 C: 认知 / 治理 / 风险约束（必须引用来源，不能假装是数据涌现的）

- "起步 ≤ Miller 7±2 条 principle"
- "stakes ≥ production 强制 hybrid"
- "聚类数量超过 7 类，人类记不住"（agent-triage）
- "二元判定（pass/fail）而非 Likert"
- **义务**：必须在出现处一句话标注来源（Miller's law / Cohen's kappa 实证 / 监管要求 / 评测领域综述某文献）；不能伪装成"数据驱动得出"
- 错误示范："起步就 7+ 条 principle 没人能稳定标"（隐含来源，看似数据驱动）
- 正确示范："起步 ≤ ~7 条 principle —— 来源：Miller 7±2 工作记忆上限 + Cohen's kappa 在 7+ 类下急剧下降的标注实证；这是**人类约束而非数据 emergent property**，即使数据涌现 12 类也只能稳定标 ≤7"

### 类 D: 默认值 / fallback（必须可被数据 override）

- bootstrap 起步默认建议 `k = elbow(min(15, corpus)/认知约束)`
- 校准默认目标 TPR/TNR ≥ 0.8（来自 Anthropic 评测实证综述 + HELM/RewardBench 经验）
- **义务**：默认值是 prior，不是事实。任何子 skill 在 run-time 都应基于实测数据（induce_run 的 size 分布、calibrate_run 的 kappa 等）建议 override 默认值；写到 `eval-design.md > numeric_thresholds:` 留痕

### eval-design.md 顶层应记录本次评测实际用的阈值与来源

```yaml
numeric_thresholds:
  # 列出本次评测**真实使用的数字** + 来源；让审计 / 复现 / 推广可追溯
  cluster_k:
    value: 5
    source: "auto via size elbow (induce_run k_max=15)"
    overridden_default: false
  min_cluster_size:
    value: 116
    source: "auto = corpus_size 11667 × 1%"
    overridden_default: false
  principle_count:
    value: 5
    source: "data-induced + Miller 7±2 cap; happens to match elbow"
    cognitive_constraint: "Miller 7±2"
  hypothesis_validation_threshold:
    value: 0.30
    source: "TODO: should be 显著高于随机基线，not absolute 30%"
    needs_review: true       # 凡 needs_review:true 都是改进项
  calibration_target_tpr_tnr:
    value: 0.80
    source: "convention from Anthropic eval skills + HELM/RewardBench"
    cognitive_constraint: null
```

任何子 skill 跑完都应 upsert 自己用到的阈值；`needs_review: true` 的条目意味着"当前还是 hypothesis 偏置 fallback，未来应改为数据驱动"。

## 核心载体：`eval-design.md`
- **stakes >= production 还选 hypothesis-only / data-only**：单方法偏置在高 stakes 下不可接受，必须 hybrid 交叉验证。
- **把 strategy 写到 principle 自己的 source 字段而不写顶层`derivation_strategy:`**：source 是单条 principle 的来源；strategy 是整轮归纳的方法选择。两者层级不同，不能混。
- **在 `eval-design.md > principles[].source` 里乱标`distilled-from-labels`**（在没真有 ≥50 人工标签时）：会让 calibrate / judge-bundle 误判可信度。hypothesis 验证过 → `hypothesis-validated`；data 涌现 → `data-induced`；两边都中 → `hybrid-promoted`；不要假装。

## 核心载体：`eval-design.md`

所有 skill 都读写**同一份** `eval-design.md`（放在用户工作目录）。Schema 见 [`./assets/eval-design.md`](./assets/eval-design.md)。要点：

- **Front-matter**（机器可读）：最小共性核心（`scenario` / `stakes` / `models` / `paths` / `deliverables` / `next_skills_suggested` / `history`）+ 每个 skill 自己的命名空间
- **Body**（人类可读）：推导叙事 —— 为什么评这些、数据从哪来、谁确认过
- **校准状态的唯一权威来源是顶层 `calibration:`**。principles / axes / layers 本身不嵌套校准字段，想知道某条是否可上线就去 `calibration.per_judge[]`里找对应 target id。
- **Design vs Report 分层**：长期沉淀写 `eval-design.md`；一次运行的快照写 `runs/<phase>/<timestamp>/report.md`（见[`./assets/eval-report.md`](./assets/eval-report.md)）；两者不互相污染
- **并发写入不保护**：本文件假设单会话顺序写入；多会话 / 多人并发跑 skill 可能互相覆盖，需要在 VCS 层串行

每个 skill 的**共同义务**：
1. 读 `eval-design.md` front-matter 了解当前状态
2. 跑完在自己的命名空间写回产出（自由决定内部结构）
3. 在 `history:` 追加一行，`by:` 字段用真实 skill name（kebab-case）
4. 更新 `next_skills_suggested:` 指向最可能的下一跳；按 `skill` 字段 upsert —— 相同 skill 覆盖理由，新 skill 追加，不再适用的显式移除

## 反模式

这是面向所有 skill 的硬性约束：

- **把 "输出好不好？" 当成单一 principle**。要具体化，每条 principle 有一个两个标注员会达成一致的 pass/fail 边界。
- **使用 Likert 评分**。二元 pass/fail 更容易行动。
- **judge prompt 要求模型先输出 verdict 再解释**。必须 reasoning-before-verdict：judge 先输出推理过程（evidence / chain-of-thought），最后一行才给判定（Pass/Fail）。来源：实证表明 CoT-then-Score 格式的 judge AUC 可达 0.97，而 verdict-first 格式因锚定效应显著更低（Zheng et al. 2023 MT-Bench; Zhu et al. 2024 LLM-as-Judge survey）。所有 `graders/*.prompt.md` 的输出格式必须是 `reasoning → verdict`；`judge-bundle` 打包时静态检查此约束。
- **部署未校准的 judge 而不标注其状态**。所有未校准 judge 必须在`calibration.per_judge[]` 里显式 `calibrated: false`；希望翻到`true` 要求 TPR/TNR 达阈值（默认 ≥0.8）。
  - 例外：`stakes: low` 下可以用未校准 judge 做诊断；`production` /
    `regulated` 下未校准项进入 CI gate 必须显式标 `low_confidence`，
    进入 judge-bundle 必须在 README 第一屏警告。
- **用模型 alias 代替钉死的版本号**。
- **把过程产物写进 `dist/`**。过程产物一律落 `runs/<phase>/<timestamp>/`。`dist/` 装最终交付物和操作性 runbook（roadmap / degradation.yaml / audit-doc），但不装 labels、原始 verdict、trace。
- **跳过 `next_skills_suggested`**。这是 skill 之间串通的核心；不写就断了用户的成长路径。
- **某个 skill 假设自己之前跑过某个前置 skill**。skill 只依赖`eval-design.md` 当前状态 + 显式声明的前置字段，不假设"上一步谁跑过"。
- **让 LLM 既合成输入又生成标签**（适用于 bootstrap 合成评测集 / redteam 合成攻击集 / distill 补样本等任何场景）。形成循环、人为虚高准确率。LLM 可以合成 input / attack prompt；label / verdict 必须来自真实系统输出 + 人工判断 / 规则。
  - **不在禁止之列的硬 ground truth**：unit test pass / reward function /
    db-state diff / executable rubric / task harness 自动评测信号——这些
    是规则可计算 / 环境可观测的，不是"LLM 给 LLM 打分"，可作为 distill /
    calibrate 的 label 来源。判别准则：**"label 是不是另一个 LLM 推理出
    来的？" 是 → 禁；否（来自代码执行 / 环境状态 / 人）→ 合法**。
- **judge model 和被评 model 同一个**（适用于 rag-quality 的 answer 生成模型、redteam 的 attacker model、prompt-regression 的 target_model 等所有场景）。会有确认偏见 / 对抗对齐放水。judge 和被评对象必须是不同模型（版本号钉死）。

## 不覆盖的场景

- **具身机器人 / 经济影响评测**：无对应原语
- **直接训练模型**：这是评测基础设施
- **持续生产监控**（dashboard / 告警 / 自动重校准）：属于 MLOps，推荐 Arize / TruLens / Datadog LLM Observability / Braintrust
- **带版本号发布的公开 benchmark leaderboard**：本集合不涉及对外发布版本数值的约束 —— 如果你要做这个，自己锁定 prompt / 模型 / 评测集
- **agent harness 内嵌的实时信号栈**（loop hook / 延迟预算 / 降级策略 / loadtest）：属于工程系统设计，需要四个硬数字（loop 位置 / p99 / 成本 /误差不对称）由你自己定，不能从数据自动推导 —— 不在 meta-eval "教练"定位内。如需要，自行参考 OpenAI Evals 的 grader 分层或 Inspect AI 的 solver 链路

命中上述之一，告知用户并停止。
