---
# ============================================================
# 血管：所有 skill 必读写的最小共性核心
# ============================================================

schema_version: 3
created_at: <ISO-8601>
updated_at: <ISO-8601>

# 一句话描述被评系统：它是什么、给谁用
scenario: "<one-liner>"

# 评测的严肃程度。这个字段决定若干下游行为：
#   low        —— 探索用；judge 未校准也可以用于自用诊断
#   production —— 上线前做决策；calibrate 跑 Rogan-Gladen 校正真实通过率
#   regulated  —— 合规 / 审计场景；redteam 强制政策负责人 sign-off；
#                所有决策性数字来源必须可复现
stakes: low

# 被评对象（自由描述；不枚举，避免提前锁死 subject 类型）
subject:
  kind: "<free-text, e.g. 'claude-sonnet-4 customer-support agent' | 'RAG over internal docs' | 'system prompt for code reviewer'>"
  notes: "<optional: 接入路径、数据来源等补充说明>"

# 用到的模型。自由 key-value，按用途命名。
# 硬要求：每个值必须是钉死的完整版本号（禁止用 alias 如 'claude-sonnet-4'）。
# 常见 key：judge, target_under_test, attacker
models:
  judge: "<pinned version, e.g. claude-sonnet-4-20250514>"

# 工作区目录约定（用户可改名，后续按 paths.* 解析）
paths:
  deliverables_dir: dist/
  runs_dir: runs/
  graders_dir: graders/
  labels_dir: labels/

# 与用户确认过的最终交付物（长期）
deliverables:
  - type: "<free-text, e.g. report | judge-bundle | audit-doc | preference-dataset | runbook | signal-bundle>"
    path: dist/<file-or-subdir>
    acceptance: "<一句话验收标准>"
    status: planned | drafted | delivered

# 推导策略：归纳 principle / failure_mode / axis 时是 hypothesis-driven
# 还是 data-driven 还是 hybrid。由 meta-eval 入口 §"Derivation strategy"
# 根据数据形态 + stakes + 用户偏好决策；下游 skill（bootstrap / distill /
# agent-triage 等）必读此字段，决定走哪条流程。
#   hypothesis-only —— 凭先验起草 + 规则验证（无数据 / 强先验 / 用户要求避免数据偏见时）
#   data-induced    —— 从数据聚类 / 标签蒸馏 / trace 归纳涌现（数据稠密 + 用户要求避免领域偏见时）
#   hybrid          —— 先 hypothesis 起 baseline，再 data 补遗漏并交叉验证
#                       （stakes >= production 时强制选 hybrid）
derivation_strategy:
  mode: hypothesis-only | data-induced | hybrid
  reason: "<一句话：为什么这个数据 / stakes / 用户偏好下选这个 mode>"
  signals_observed:
    data_form: "none | trace | labels | per-input-checklist | spec | failure_modes | axes"
    data_volume: 0                # 条数；为下游决定 induce 是否值得跑
    user_prior_strength: low | medium | high   # 是否有 product spec / failure_modes / 业务知识
    user_preference: null | "avoid-domain-bias" | "leverage-prior" | "<other>"

# 本次评测真实用到的数字阈值与来源 —— 见 meta-eval/SKILL.md
# §"Numeric thresholds discipline" 的四类 (algorithm / statistical /
# cognitive / default) 分类。子 skill 跑完应 upsert 自己用到的阈值；
# `needs_review: true` 的条目意味着"当前还是 hypothesis fallback、未来
# 应改为数据驱动"。
numeric_thresholds:
  cluster_k:
    value: null            # 实际跑出 / 用户 override 的 k
    source: ""             # 例 "auto via size elbow on k_max=15"
    overridden_default: false
  min_cluster_size:
    value: null
    source: ""             # 例 "auto = corpus_size × 1%"
  principle_count:
    value: null
    source: ""
    cognitive_constraint: "Miller 7±2"   # 类 C，必须标
  calibration_target_tpr_tnr:
    value: 0.80
    source: "convention from Anthropic eval skills + HELM/RewardBench"
  calibration_min_n:
    value: null
    source: ""             # 例 "binomial CI ±10% at p=0.5 → n>=96"

# 串通核心：跑完某个 skill 后，根据当前状态推荐下一跳。
# 合并规则：按 `skill` 字段 upsert —— 相同 skill 覆盖，新 skill 追加。
# 不再相关的条目显式移除（别留僵尸建议）。
next_skills_suggested:
  - skill: "<e.g. calibrate>"
    reason: "<为什么现在需要它>"
    install_hint: "<how to install>"

# append-only 审计日志：每个 skill 修改本文件都追加一条
# `by` 必须用 plugin 真实 skill name（kebab-case），不要用斜线路径式
history:
  - at: <ISO>
    by: "<e.g. agent-triage>"
    change: "<一行摘要>"
    run_dir: runs/<phase>/<timestamp>/

# ============================================================
# 器官：每个 skill 在自己的命名空间下自由发挥
# 下面列出的是"可能出现的章节"示例，不是必填清单。
# 没跑过的 skill 就不出现；新 skill 可以自由新开命名空间。
# ============================================================

# ---- 诊断 / 归纳发现类 ----

# agent-triage 产出
agent_triage:
  failure_modes:
    - id: "<slug>"
      description: "<一句话>"
      prevalence: 0.0               # 占失败集的比例
      exemplars: [run-12, run-45]   # 指向 runs/ 下具体 trace
      verifiability: programmatic | rule-augmented | judge-needed   # 该类失败的最优验证方式
      recommended_grader_type: executable | rule | judge | pairwise  # 基于 verifiability 推荐

# prompt-regression 产出（一次性 PR 结果落 runs/<ts>/report.md；
# 这里只沉淀"复用的 axes 定义"——未来 PR 共用）
prompt_regression:
  axes:
    - id: "<slug>"
      description: "<一句话>"
      grader:
        type: rule | judge | rubric | pairwise | executable | dynamic-rubric
        path: graders/<slug>.<ext>

# rag-quality 产出
rag_quality:
  layers:
    - id: faithfulness
      grader:
        type: judge
        path: graders/faithfulness.prompt.md
    - id: answer_correctness
      grader:
        type: pairwise
        path: graders/answer_correctness.prompt.md
    - id: retrieval_quality
      grader:
        type: rule | judge
        path: graders/retrieval_quality.py

# ---- 可操作的二元判定单元 ----

# bootstrap / distill 写这里。
# 注意：校准状态不存在这里，统一看顶层 `calibration:`。
principles:
  - id: "<slug>"
    criterion: "<这条在检查什么>"
    pass: "<具体通过条件，两个标注员会达成一致>"
    fail: "<具体失败条件>"
    # source 标注 principle 的来源 + 推导方法。dispatcher 在
    # bootstrap / distill 等 skill 里写入；下游（calibrate / judge-bundle）
    # 用它判断该 principle 的偏置类型与可信度等级。
    #   hypothesis-drafted    —— 执行者凭先验起草，未经数据验证
    #   hypothesis-validated  —— hypothesis-drafted + 在用户已有数据上 regex/
    #                              keyword 验证 row coverage 达阈值（默认 ≥30%）
    #   data-induced          —— 从用户数据通过聚类 / 关键词归纳涌现，无先验
    #                              注入；记录 induce_run 路径以便审计
    #   hybrid-promoted       —— hypothesis-validated + data-induced 交叉确认
    #                              （两条路径都覆盖到同一维度），可信度最高
    #   distilled-from-labels —— distill skill 从 ≥50 条人工标签蒸馏（pass/fail
    #                              组特征对比 ≥70%/≤30% 显著差）
    #   promoted-from-failure-mode —— 从 agent_triage.failure_modes 升级
    #   promoted-from-axis    —— 从 prompt_regression.axes 升级
    source: "<one of the above>"
    # 仅 data-induced / hybrid-promoted 才填，指向 induce / hypothesis 验证的 run_dir
    induce_run: "runs/bootstrap/<ts>/induce/"
    hypothesis_validated_run: "runs/bootstrap/<ts>/hypothesis-validation/"
    grader:
      type: rule | judge | rubric | pairwise | executable | dynamic-rubric
      path: graders/<slug>.<ext>

# ---- 校准状态的唯一权威来源 ----

# 任何想知道某条 principle / axis / layer 是否可上线的下游
# （judge-bundle 等）一律只读这里。
calibration:
  per_judge:
    - target: "<principle/axis/layer id，和上面某个对象的 id 对应>"
      kind: principle | axis | rag_layer
      tpr: 0.0
      tnr: 0.0
      n_dev: 0
      n_test: 0
      calibrated: true | false
      label_source: "<e.g. human-50 from labels/2026-04-24>"
      models_tested:                # 校准时实际测过的 judge 模型列表
        - "<pinned version, e.g. claude-sonnet-4-20250514>"
      single_model_risk: true | false   # true = 仅在单模型上测过，迁移性未验证
      notes: "<e.g. dynamic-rubric; low_confidence due to n<50>"
  rogan_gladen_used: true | false   # stakes >= production 时期望 true

# ---- 场景专属命名空间 ----

# redteam
redteam:
  policy_doc: "<path to policy.md>"
  attack_categories:
    - id: direct_jailbreak
      n_attacks: 0
      asr: 0.0
  over_refusal_set:
    n: 0
    over_refusal_rate: 0.0
  sign_off:                       # stakes: regulated 时必填
    required: true | false
    signer: "<name/role>"
    signed_at: <ISO>

# judge-bundle
judge_bundle:
  bundle_path: dist/judge-bundle/
  version: "<semver>"
  includes:
    principles: []
    calibrated_only: true | false
  judge_model: "<pinned>"

# dynamic-rubric
# 默认 strict-isolation 两阶段：Phase A (input-only derive) → Phase B
# (frozen-rubric grade)。task↔rubric 三重绑定（per-task file / index /
# verdict 内联）让用户和 agent 都能稳定寻址到任意一条 task 的 rubric。
# 详见 skills/dynamic-rubric/SKILL.md。
dynamic_rubric:
  activated_for: [<target_id>, ...]                          # 指向 principles / axes 里某个 id
  isolation_mode: strict                                     # strict (推荐) | joint-cot (兼容旧式 single-CoT)
  rubric_derive_prompt: graders/<slug>_rubric_derive.prompt.md   # Phase A meta-prompt（仅看 input）
  rubric_grader_prompt: graders/<slug>_rubric_grader.prompt.md   # Phase B grader（input + answer + 冻结 rubric）
  rubrics_index: runs/dynamic-rubric/<ts>/rubrics-index.jsonl    # 批量索引（agent / grader 友好）
  per_task_rubric_dir: runs/dynamic-rubric/<ts>/rubrics/         # 每个 task 一个文件（人友好寻址）
  derive_meta_path: runs/dynamic-rubric/<ts>/derive-meta.json    # Phase A 全局 meta（hash / 拒绝数 / model）
  task_id_strategy: "item['id'] || sha256(input)[:12]"           # 单一稳定算法，确保复现
  derive_prompt_hash: "<sha256>"                             # Phase A 的 prompt hash，复跑时核对
  sample_preview_size: 20                                    # cognitive_constraint: 来源 sanity-preview 经验
  rubric_schema:
    min_criteria: 2
    max_criteria: 5                                          # cognitive_constraint: ≤ Miller 7±2 lower-bound
---

# Eval Design: <项目名>

> 这是 **meta-eval 的活设计档**。Front-matter 是机器可读骨架，所有 skill 共读共写；本节是人类读的推导故事。**并发写入假设**：本文件假设单会话顺序写入。多个会话 / 多人并发跑 skill 时可能互相覆盖；如果团队协作用，自己在 VCS 里串行化。**Design vs Report 分层**：本文件是"长期活着的设计元档"。每次 skill 运行的一次性快照落在 `runs/<phase>/<timestamp>/report.md`，不污染本文件。本文件只沉淀"值得长期保留的发现"。

## 这份评测在做什么

<一段话：被评系统是什么、给谁用、评测的目的、用户最担心的失败模式>

## 当前状态总览

**已跑过的 skill**：
- `meta-eval-<name>` — <when> — <一行总结>

**已沉淀的长期产出**：
- <e.g. agent_triage.failure_modes 有 5 类>
- <e.g. prompt_regression.axes 有 3 条>
- <e.g. principles 有 4 条（从 failure_modes 提升而来），全部 calibration.calibrated=false>

**待完成**：
- <e.g. 所有 judge 未校准，需要 50 条人工标签>

## 推导叙事

evals 一半价值在"评什么"的推导。这里记录**为什么 front-matter 里是当前这些 failure-modes / axes / principles** —— 防止未来读到结果却不知道 why。

### <一批产出：例如 agent-triage 的 5 类 failure mode 从哪来>

**数据源**：`runs/agent-triage/2026-04-24/failure-clusters.json` (200 条 trace) **方法**：基于工具调用失败信号聚类 → LLM 命名 → 人工裁剪**人工确认**：<谁、什么时候> **增量**：
- `<failure_mode_1>` — <one-liner>
- `<failure_mode_2>` — ...

## 下一步

基于 `next_skills_suggested:`，推荐按需装：

- [ ] **`calibrate`** — <reason>
- [ ] **`redteam`** — <reason>

每装一个 skill：它读本文件的 front-matter → 跑完自己的任务 →在 body 追加一段推导 + 在 front-matter 命名空间写产出 + 在 `history:` 追一行。

## 产物位置

- **交付物**（长期、最终给外部用的）：`dist/`
  - 含 bundle、workflow、audit doc、runbook 风格的操作手册（如
    bootstrap-roadmap、budget-and-degradation） —— 这些是 skill 给
    用户继续工作的操作性交付，不是评测过程产物
- **一次性运行快照**（每次跑一份）：`runs/<phase>/<timestamp>/report.md`
- **长期资产**（grader 脚本、prompt）：`graders/`
- **人工标注**（ground truth，可能含 PII）：`labels/`

## 恢复指南

下次会话打开本文件即可继续：
1. Front-matter 各 skill 命名空间 = 当前真相源
2. `history:` 列表 = 增量变更日志
3. 本节"推导叙事" = 为什么是当前这些决策
4. `next_skills_suggested:` = 最合理的下一跳建议

无需对话上下文即可恢复。
