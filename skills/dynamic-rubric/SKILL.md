---
name: dynamic-rubric
description: >
  当任务多样性极高（每条 input 的成功标准都不一样）、固定 principles
  不适用时使用。**默认走分离式两阶段流程**：先在仅看 input（不含
  answer）的隔离上下文里给每条 task 预生成 2-5 条二元 rubric，落到稳定
  task_id 寻址的 artifact；再用统一 rubric grader 读 task_id 对应 rubric +
  answer 评分。消除"看着 answer 反推 rubric"的信息泄漏。适用于开放式
  任务（通用助手、编程助手、多域 QA）和从 prompt-regression / rag-quality /
  distill 升级异质 axis 的场景。写入 eval-design.md 的 dynamic_rubric
  命名空间并把对应 principle/axis 的 grader.type 改为 dynamic-rubric。
---

# Dynamic Rubric

**你的任务太异质，固定 principle 不适用 —— 让 judge 给每条 input 预生成 rubric，再用统一 grader 评分。** 默认 `strict-isolation`：rubric 推导阶段**只看 input、不看 answer**，避免"看到 answer 反推自圆其说式 rubric"的信息泄漏。

## 触发场景

- `prompt-regression` / `rag-quality` / `agent-triage` 跑完发现任务异质：不同 input 的"好"标准差太多，单一 principle 打分不稳定
- 开放式系统（通用助手、多域 QA、编程助手）
- 用户手动装，明确说"每条 input 都要不同标准"

## 前置条件

**以下三条同时满足才适合走 dynamic-rubric；若任一不满足，见括号里的替代路径：**

1. **任务异质性高**：不同 input 的"成功"标准差异大，5–7 条贯穿性 principle 无法稳定覆盖所有样本。（如果异质性低 / 任务同质 → 走 `distill` + principle judge 更经济。）
2. **输出无可执行 ground truth**：无法用 db assert / unit test / reward function / executable rubric 自动判定。（如果有可执行 ground truth → 优先走 `distill` 的 data-induced 路径，直接把 ground truth 当 label 蒸馏 principle，成本远低于 per-input rubric + stability 校准。）
3. **接受 rubric-stability 校准复杂度**：calibrate 子流程会在 per-item-agreement 之上额外跑 rubric-stability 检验（同一 input 多次 derive 的 rubric 是否一致）。若团队没有预算或时间跑这一步，应降级到 principle judge（接受覆盖度损失）。

**额外技术前置：**

- `eval-design.md` 里已有 principle 或 axis 想升级为 dynamic rubric
- 或用户指定新的评测维度名（例如 "output quality"）需要 dynamic rubric
- 输入样本必须能识别稳定 `task_id`：优先 item 自带 `id` 字段；fallback 使用 `sha256(input_text)[:12]`（脚本自动算）

## 信息隔离原则（本 skill 的核心反信息泄漏护栏）

| 阶段 | 可见字段 | 不可见字段 | 产物 |
|---|---|---|---|
| Phase A: derive | `input` (+ `task_id`) | `answer` / `output` / `response` | 该 task 的 rubric (2-5 条 binary criteria) |
| Phase B: grade  | `input` + `answer` + **冻结 rubric** | rubric 的修改权 | per-criterion verdicts + overall pass/fail |

Phase B 的 grader prompt 必须以 system message 显式声明"rubric 已冻结，不得新增 / 删除 / 修改"。`derive_rubrics.py` 在写 prompt 之前会做静态扫描拒绝包含 `answer` / `output` / `response` 等字段名的 derive prompt（绕过的话每条 verdict 会留 `isolation_violation: true`，下游 calibrate 会扣分）。

## 自动流程

### Step 1: 选定要 dynamic 化的 axis / principle

从 eval-design.md 读候选，询问用户：

```
以下 axis/principle 可能适合 dynamic rubric（检测为异质任务）:

  - prompt_regression.axes.helpfulness  (样本跨 5+ 种任务类型)
  - principles.output_quality           (无固定边界难校准)

选哪个升级？
```

### Step 2: 准备两套 prompt 模板

从本 skill 的 assets 拷出两个模板到用户工作区：

- `graders/<slug>_rubric_derive.prompt.md` ← `assets/rubric_derive.prompt.md`
  - **input-only meta-prompt**：要求 LLM 凭 input 单边推导 2-5 条 binary
    criteria；显式禁止假设具体 answer 形态
- `graders/<slug>_rubric_grader.prompt.md` ← `assets/rubric_grader.prompt.md`
  - **冻结 rubric grader**：把已生成 rubric 当作不可变 system 上下文，
    grader 只输出 per-criterion 判决与 overall pass/fail

两个模板都使用 `{critique, result}` 输出格式（先推理后判决，与本 repo 其他 judge 一致）。

### Step 3: Phase A —— Rubric pre-derivation（input-only）

跑 `./scripts/derive_rubrics.py`：

```bash
python scripts/derive_rubrics.py \
  --inputs <path-to-jsonl-or-json>       # 每行至少含 input 字段
  --derive-prompt graders/<slug>_rubric_derive.prompt.md
  --run-dir runs/dynamic-rubric/<ts>/
  # 默认 --strict-isolation；想测旧式 single-CoT 用 --joint-cot（不推荐）
```

脚本责任：
- 为每条 item 计算 `task_id`：取 `item['id']`；缺失则 `sha256(input)[:12]`
- **拒绝任何把 `answer/output/response` 字段塞进 derive prompt 的尝试**（静态扫描 prompt 文本 + dry-run 一次确认 placeholder 集合）
- 调用 LLM 生成 rubric → 校验 schema（list of {id, criterion, pass, fail}，长度 2-5；硬约束来源：grader 的 critic 数量上限取认知约束 ≤ Miller 7±2 的下限近似 + 经验：>5 条权重稀释，<2 条等于没判断）
- 落盘三处一致写入：
  - `runs/.../rubrics/<task_id>.json` —— per-task 文件（人友好）
  - `runs/.../rubrics-index.jsonl` —— 一行一个 task（批量友好）
  - `runs/.../derive-meta.json` —— 全局 meta（derive_prompt_hash /
    isolation_mode / model / 抽样数 / 拒绝条数）
- stdout 只打总数 / 通过 schema 数 / 拒绝原因摘要（**不打每条 rubric**）

per-task rubric 结构示例：

```json
{
  "task_id": "9f3a72e1c4b8",
  "input_hash": "sha256:9f3a72e1c4b8...",
  "input_excerpt": "Write a SQL query to get top customers...",
  "rubric": [
    {"id": "c1", "criterion": "...", "pass": "...", "fail": "..."},
    {"id": "c2", "criterion": "...", "pass": "...", "fail": "..."}
  ],
  "rubric_hash": "sha256:...",
  "derive_prompt_hash": "sha256:...",
  "isolation_mode": "strict",
  "derived_at": "<ISO>",
  "judge_model": "<pinned>"
}
```

`isolation_mode: strict` 是默认且推荐；`joint-cot` 是兼容旧式（保留为对照实验入口，不建议用于上线评测）。

### Step 4 【唯一 confirmation】—— 抽样预览

从生成结果抽 ≤20 条样本一并展示用户（**经验上限**：来源 Anthropic / Hamel `evals-skills` 调研里 sanity-preview 的常见样本数 —— 看到 ≤20 条人就能稳定判断 rubric 合理性，再多没有边际收益；这是 cognitive constraint 而非 hypothesis）：

```
[isolation_mode: strict] 已为 200 条 task 预生成 rubric。抽样 ≤20 条预览：

样本 1 (task_id=9f3a72e1):
  input: "Write a SQL query to get top customers by sales"
  rubric (Phase A 仅看 input 推出):
    c1 使用了正确表名和 JOIN
    c2 有 ORDER BY ... DESC LIMIT
    c3 结果按销售额排序

样本 2 (task_id=b21cef88):
  input: "Explain quantum entanglement to a 10 year old"
  rubric (Phase A 仅看 input 推出):
    c1 用类比而非公式
    c2 不使用 superposition / qubit 等术语而不解释
    c3 长度 ≤ 200 字

isolation 状态：
  strict-isolation: 200/200 通过（derive prompt 不含 answer/output）
  rubric schema: 200/200 通过（每条 2-5 binary criteria）
  rubric_stability (sample): 18/20 同 input 跑 3 次 ≥2/3 重叠

rubric 分布合理吗？
  (a) 继续，进入 Phase B 全量评分
  (b) 调 derive meta-prompt（哪里不对）
  (c) 某条 task 的 rubric 不合适 → 改 per-task 文件并重跑
```

### Step 5: Phase B —— 用统一 grader 跑全量

用 `../meta-eval/scripts/judge_runner.py` 的 `run_batch()`，judge_fn 内部读 `task_id` → 查 `rubrics-index.jsonl` 拿到 rubric → 用`graders/<slug>_rubric_grader.prompt.md` 喂给 LLM。

verdict 写 `runs/dynamic-rubric/<ts>/verdicts.jsonl`，每行：

```json
{
  "item": {"task_id": "9f3a72e1", "input": "...", "answer": "..."},
  "rubric_ref": {
    "task_id": "9f3a72e1",
    "rubric_hash": "sha256:...",
    "path": "runs/dynamic-rubric/<ts>/rubrics/9f3a72e1.json"
  },
  "rubric_inline": [...],
  "per_criterion": [{"id": "c1", "verdict": "pass"}, ...],
  "verdict": "pass",
  "isolation_violation": false
}
```

`rubric_inline` 是冗余但故意：审计时不需要二次跳文件即可看到当时用了什么。

### Step 6: 写 eval-design.md

```yaml
dynamic_rubric:
  activated_for: [helpfulness]
  isolation_mode: strict                       # strict | joint-cot
  rubric_derive_prompt: graders/helpfulness_rubric_derive.prompt.md
  rubric_grader_prompt: graders/helpfulness_rubric_grader.prompt.md
  rubrics_index: runs/dynamic-rubric/<ts>/rubrics-index.jsonl
  per_task_rubric_dir: runs/dynamic-rubric/<ts>/rubrics/
  task_id_strategy: "item['id'] || sha256(input)[:12]"
  sample_preview_size: 20      # cognitive constraint, see Step 4
  derive_prompt_hash: <sha256>
  rubric_schema:
    min_criteria: 2
    max_criteria: 5            # cognitive_constraint: ≤ Miller 7±2 下限近似

prompt_regression:
  axes:
    - id: helpfulness
      description: "每条 input 在隔离上下文里预生成 2-5 条专属 criteria，再统一 grader 评分"
      grader:
        type: dynamic-rubric
        path: graders/helpfulness_rubric_grader.prompt.md
        # 注意：grader.path 指 grader prompt（Phase B）；
        #   derive 阶段路径在 dynamic_rubric.rubric_derive_prompt 里

next_skills_suggested:
  - skill: calibrate
    reason: "dynamic-rubric judge 走 calibrate 的 dynamic-rubric 子流程；包含 information-isolation / derive-stability / rubric-sanity 三指标"

history:
  - at: <ISO>
    by: dynamic-rubric
    change: "把 helpfulness 升级为 dynamic rubric (strict-isolation 模式)；200 条 task 预生成 rubric，抽样预览通过"
    run_dir: runs/dynamic-rubric/<ts>/
```

### Step 7: 写 runs/dynamic-rubric/<ts>/report.md

详细数据：
- isolation_mode + 拒绝样本数（如有）
- rubric schema 分布（criteria 数直方图）
- Phase A 失败原因清单（schema 不通过 / 字段泄漏拦截）
- Phase B verdict 分布 + per-criterion pass rate
- top-K rubric 复用情况（同一 input_hash 是否产生不同 rubric → 不稳定信号）

## 产出清单

| 文件 | 内容 |
|---|---|
| `eval-design.md` | `dynamic_rubric:` 命名空间 + 升级后的 axis grader 引用 |
| `graders/<slug>_rubric_derive.prompt.md` | input-only derive meta-prompt |
| `graders/<slug>_rubric_grader.prompt.md` | 冻结 rubric grader prompt |
| `runs/dynamic-rubric/<ts>/rubrics/<task_id>.json` | per-task rubric（人友好寻址） |
| `runs/dynamic-rubric/<ts>/rubrics-index.jsonl` | 批量索引（agent / grader 友好） |
| `runs/dynamic-rubric/<ts>/derive-meta.json` | derive 阶段 meta（hash / mode / model） |
| `runs/dynamic-rubric/<ts>/verdicts.jsonl` | 每条 sample 的 grading verdict + rubric_ref + rubric_inline |
| `runs/dynamic-rubric/<ts>/report.md` | 一次性快照（schema 分布 / isolation / rubric_stability） |

脚本：
- `./scripts/derive_rubrics.py` —— 本 skill 专属的 Phase A 入口，`--demo` 可零配置跑通；落 per-task 与 index 双写
- `../meta-eval/scripts/judge_runner.py` —— 共享 Phase B 骨架（用`run_batch` 跑 grader judge_fn）

## 关键反模式

- **单次 CoT 同时看 input + answer 推导 rubric 再评分（旧式 joint-cot）**。这是本 skill 重写要解决的核心信息泄漏：rubric 会偏向于让当前 answer 通过自己定的标准。默认 `strict-isolation` 必须在 derive prompt 里屏蔽 answer 字段。
- **分两次 LLM 调用但仍把 answer 喂进 derive 阶段**。两次调用不等于信息隔离；隔离的关键是 derive prompt 的字段集合 ⊂ {input, task_id}。脚本会扫 prompt 文本，命中 `answer`/`output`/`response` 类 placeholder 会拒跑。
- **允许 rubric 空或 >5 条**。空的等于没判断；>5 条权重稀释。derive prompt 模板里硬约束 2-5 条；schema 校验拒收越界结果。来源：cognitive constraint ≤ Miller 7±2 下限近似 + 经验。
- **rubric 与 task 没有稳定绑定**。rubric 必须以 `task_id` 为主键落盘三处（per-task 文件 / index / verdict 内联），不要只放对话上下文。内联是冗余的，但保证审计时无须跨文件跳转。
- **用 LLM 推导的 rubric 当作"数据事实"归档**。rubric 是 per-task 的临时判断标准，不是该沉淀到 `principles:` 的稳定规则。想沉淀的话走 `distill`。
- **对 dynamic-rubric judge 按 principle-judge 的方式算 TPR/TNR 就完事**。rubric 是 per-task 变化的，固定 pass/fail 标签无法对齐；要走`calibrate` 的"dynamic-rubric 校准子流程"（information-isolation / derive-stage-stability / rubric-sanity 三指标，完整定义在 calibrate 那里，本 skill 不重复）。三条都达标才能 `calibrated: true`。
- **rubric 是 strict-isolation 模式生成、grader 又允许 LLM 改写 rubric 导致 isolation 在 Phase B 失效**。grader prompt 必须以 system 角色钉死 "rubric is frozen; do not modify"；任何修改企图记 `isolation_violation: true`。
- **task_id 不稳定**（每次 derive 用不同 hash 函数 / 加盐 / 用时间戳）。绑定就断了，无法复现也无法做 rubric_stability 校准。`derive_rubrics.py`规定 `sha256(input)[:12]` 为唯一 fallback 算法。

## 实证参考

- 信息泄漏诊断模式来自 Anthropic Skills 协议中 "judge 不应同时充当 spec-author 与 spec-grader" 的隔离原则；
- per-task rubric 寻址的三重绑定模式（per-file / index / inline）参考 HELM scenario 注册与 Inspect AI 的 task ID 设计；
- rubric 数量上限 ≤ 5 来源：Miller 7±2 工作记忆上限的下限近似 + Cohen's kappa 在 ≥7 类下急剧下降。详见[`docs/meta-eval-research-report.md`](../../../docs/meta-eval-research-report.md)。
