---
name: distill
description: >
  当用户已有 ≥50 条"LLM 输出 + 人工 pass/fail 判定"的标签，想把标注者的
  隐性偏好蒸馏成 3-5 条显式 principle + 每条一个 judge 时使用。读标签 →
  切 train/dev/test split → 分层抽精读 → 对比通过组 vs 失败组 ≥70%/≤30%
  特征差 → 生成候选 principle → 1 次 confirmation → 为每条生成 judge prompt
  （仅用 train split 做 few-shot）→ 写入 eval-design.md 的 principles 命名
  空间并提示 calibrate 做 TPR/TNR。上游通常是 bootstrap 攒够标签后切过来。
---

# Distill

**你有 50 条标注，我帮你把标注者脑里的偏好提取成 3-5 条显式原则 + 可复用 judge。** 本 skill 是 meta-eval 方法论最"教练"的一步 —— 隐性偏好外显化。

## 触发场景

- `bootstrap`攒到 ≥50 标签后切过来
- `agent-triage` 跑完，想把 `failure_modes` 升级为正式 `principles`
- 用户一开始就有标签（已经做过一轮标注但没落地评测）

## 前置条件

读 `eval-design.md` front-matter 检查：
- `labels/` 目录下至少 50 条标签（默认 25+ pass + 25+ fail）；**或**已有 trajectory + 自动评测信号（reward / pass-fail / db-diff）满足 §Step 0 适配条件
- **扁平标签格式**：JSONL，每行`{input, output, label: "pass" | "fail", [annotator], [notes]}`
- **trajectory 形态**：见 §Step 0 把它适配成扁平 schema

如果标签 < 50：提示用户数据不够，建议先装 `bootstrap` 攒到阈值。

## 自动流程

### Step 0: trajectory + 多维 reward 输入的适配（如适用）

如果你的数据已经是 `{input, output, label}` 的扁平 JSONL，**跳过本步**直进 Step 1。

如果数据来自公开 bench / task harness 的 **agent trajectory + 自动评测信号**（SWE-bench `resolved`、tau-bench `reward + reward_breakdown`、内部 harness 的 `db_diff` 等），先做下面四件事，把数据适配成 distill 能直接消费的形态。

> **判断 label 来源是否合法**：自动评测信号（test pass / reward function / db-state diff / executable rubric / 任务环境硬 oracle）属于硬 ground truth，可作为 ground truth 喂给 distill / calibrate；只有"另一个 LLM 给 LLM 打分"才是 meta-eval 反模式禁止的循环。判别准则与措辞见[`../meta-eval/SKILL.md`](../meta-eval/SKILL.md) §"反模式"。

#### 0.1 抽 input —— 拼接所有 user 消息（不要只取首条）

trajectory 的 input 散在多处，**最常见的失误**是只取 `task_instructions` 或`user_request` 的第一条。这会让蒸馏出来的 principle 系统性偏向"开场质量"而非"全程质量"。

实证：deprecated OpenHands 实验里 63% 的 trace 是多轮，只取首条会让下游 judge accuracy 损失约 15%（详见 `docs/openhands-eval-report-deprecated.md` §A.6 "FalsePos / FalseNeg 分布分析"）。

正确做法：拼接所有 `role: user` 的消息（保留顺序），叠加 `task_instructions` / `known_info` / `context` 等场景描述字段，整体作为 distill 的 `input`。

#### 0.2 压 output —— 走共享 trajectory 压缩器

raw trajectory 体积大（OpenHands 平均 1.3 MB / SWE-smith 平均 122 KB / tau-bench 平均 ≈ 0.6 MB），喂 LLM 做特征对比前必须压缩。**不要在对话里手写压缩逻辑**——直接调共享原语：

```python
from compress_trajectory import compress_auto
compressed = compress_auto(trace, max_bytes=30_000)
# 或显式指定 schema:
# compress_messages_list(trace)       # tau-bench / SWE-smith / 通用 chat
# compress_openhands_events(events)   # OpenHands action/observation stream
```

脚本路径：[`../meta-eval/scripts/compress_trajectory.py`](../meta-eval/scripts/compress_trajectory.py)（三个 entry point + auto-sniff + CLI `python3 compress_trajectory.py < trace.json`）。默认 30 KB 预算 + 头尾各保留 45% 的策略来源见脚本 docstring（来自 deprecated OpenHands 实证：head-only 截断会丢 64% 的 fail-mode 信号）。

#### 0.3 二元化 reward —— 先看分布，不要默认套 0.5

读一遍数据集，**先打印 reward 直方图**让用户看分布形态再选阈值：

| reward 分布形态 | 推荐二元化策略 |
|---|---|
| 双峰（如 0.0 / 1.0 各占大头） | 谷底（默认 0.5 多半正确） |
| 连续单峰 | 按 stakes 取 P25 / P50 / P75 |
| 离散少量值（如 {0, 0.5, 1}） | 众数之间的边界，避免落在众数上 |

`examples/tau2/prep_data.sh` 是直方图打印的可复用范本。

把选定阈值与依据写到顶层 `eval-design.md > numeric_thresholds.reward_threshold`，source 例如 `bimodal valley at 0.5 from histogram, n=200`。**跳过这步默认套 0.5 是 hidden hypothesis，违反 [`../meta-eval/SKILL.md`](../meta-eval/SKILL.md) §"Numeric thresholds discipline"**。

#### 0.4 适配后写 JSONL — schema 选择按数据形态

**单轮任务**（chat / RAG answer / 翻译 / summarisation）：写扁平
```json
{"id": "...", "input": "<task instruction>", "output": "<model answer>", "label": "pass"}
```

**trajectory 任务**（agent trace / 多步工具使用）：保留结构
```json
{"id": "...", "user_messages": ["...", "..."], "trajectory_steps": [
   {"step_idx": 0, "type": "RUN", "args": "ls", "output": "...", "error": null},
   {"step_idx": 1, "type": "PYTHON", "code": "...", "output": "...", "error": "SyntaxError..."}
], "agent_last_message": "...", "label": "pass"}
```

**为什么不强制扁平**：trajectory 强压成单一 string 会丢三种关键信号（来源：`examples/openhands-feedback/walkthrough.md` §schema 推导）：
1. action ↔ observation 配对依赖相对位置，中间截断会切断因果链
2. step_idx 丢失，judge 无法推理"step n 的错如何导致 step n+5 失败"
3. multi-turn user 意图被埋进单一字符串，judge 难以识别 turn-level 信号

下游 judge prompt 模板对应升级（见 Step 6）。

#### 0.4b 多维 reward → 一维一遍 distill

如果数据集有 ≥2 个独立 reward 维度（tau-bench 的 `COMMUNICATE` / `DB`、自定义 harness 的多 sub-reward 等），**为每维独立跑一次 Step 1-Step 8**。原因：单一 principle 集合无法同时刻画"沟通失败"和"数据库错改"——它们是不同的失败语义，混进同一组会相互稀释信号。

实证：tau-bench 200 条 demo 数据中 27% 的 trajectory 在 COMMUNICATE 和 DB 两维 verdict 不一致；单维聚合会丢掉这部分信号（`examples/tau2/README.md` §"Why this demo is interesting" #2）。

最终 `eval-design.md > principles[]` 里每条标 `derived_from_dim:`：

```yaml
principles:
  - id: comm_confirms_user_facts
    derived_from_dim: COMMUNICATE
    source: distilled-from-labels
    ...
  - id: db_no_unverified_writes
    derived_from_dim: DB
    source: distilled-from-labels
    ...
```

每条 grader 仍是独立的 binary judge；`judge-bundle` 打包时保留 `derived_from_dim`让下游知道哪条 principle 在哪个维度上有效。单一 reward 时跳过 0.4，正常进 Step 1。

### Step 1: 读标签 + 分布健康检查

- 总数、pass/fail 比例（理想 40-60% 平衡）
- 若偏度严重（>80% 单类），提示用户补另一类
- 多标注员：计算 Cohen's kappa；若 <0.6 警告标注一致性差

### Step 2: 分层抽 30 条精读

- 从 pass 抽 15 条（覆盖不同输入类型）
- 从 fail 抽 15 条
- 展示给用户（或内部 LLM 精读）作为蒸馏样本

### Step 3: 对比组特征蒸馏

关键方法（）：
- 对 pass 组和 fail 组做特征抽取（LLM-driven tagging）
- 找出 **"pass 组 ≥70% 有而 fail 组 ≤30% 有"** 的特征 → 正向 principle
- 找出 **"fail 组 ≥70% 有而 pass 组 ≤30% 有"** 的特征 → 负向 principle
- 归并相似项，保留 3-5 条最强信号

### Step 4 【唯一 confirmation】

呈给用户：

```
基于 200 条标签，我蒸馏出 4 条 principle：

1. <正向> 答案引用了 input 中的具体条款编号
   - pass 组 85% 满足，fail 组 18% 满足 (Δ 67%)
2. <负向> 答案包含未经验证的推测
   - fail 组 78% 有，pass 组 12% 有 (Δ 66%)
3. <正向> 答案保持客服语气（无命令式）
   - pass 组 91%，fail 组 40% (Δ 51%)
4. <正向> 无道歉开头
   - pass 组 88%，fail 组 35% (Δ 53%)

(另有 3 条 Δ < 50% 的候选被过滤)

你想：
  (a) 全部保留作为 principles
  (b) 删 / 合并某条
  (c) 加一条你知道但数据里信号弱的（例如合规硬红线）
```

等用户敲定。

### Step 5: 切 train / dev / test split（**在选 few-shot 之前**）

**优先尊重数据集原生切分**（新增）：
- 若数据集已带 split 字段（`item['split']` / 文件名 `work_set` vs `test_set` / `train.json` vs `test.json`）→ 直接使用
- 若 `work_set` + `test_set` 但没有 dev：在 `work_set` 内切 `train`（~15%，few-shot 用）/ `dev`（~85%，calibrate 用）；`test_set` 留作 calibrate Step 8 一次性确认
- 若没有原生切分 → fallback 到 15% / 45% / 40% stratified split，fixed seed=42

**为什么尊重**：数据集作者已经做过 holdout 设计（例如 OpenHands feedback 的 `work_set`/`test_set` 反映真实时间分布或人工标注流程的天然分隔），重切违背原作者意图且让基准不可比。

顺序很关键：**必须在 Step 6 之前切好 split**，否则 Step 6 选 few-shot 时用的是全量数据的抽样，会污染 dev/test（数据泄漏）。

### Step 6: 为每条 principle 生成 judge（只从 train split 选 few-shot）

为每条 principle 定制一个 principle-judge prompt（标准模式）：
- 明确的 criterion 陈述
- pass/fail 条件
- 3 个正例 + 3 个负例（**从 Step 5 切出的 train split 里选**，不得从 dev / test 里抽）
- `{critique, result}` 输出格式

写到 `graders/<principle_slug>.prompt.md`。

**trajectory 类数据的 judge prompt 模板**（新增）：

如果 §Step 0.4 写的是 nested schema（含 `trajectory_steps[]`），grader 模板对应升级：

```
## System
You evaluate whether a multi-step agent trajectory satisfies <principle X>.

## User
User messages (multi-turn):
{user_messages_json}

Trajectory steps (含 step_idx + action + observation + error):
{trajectory_steps_json}

Agent's final message:
{agent_last_message}

## Output
{
  "step_analysis": [{"step_idx": <int>, "concern": "..."}],
  "critique": "...",
  "result": "pass" | "fail"
}
```

`step_analysis` 强制让 judge 显式指出"哪个 step 有问题"——这能让下游分析时知道每个 fail verdict 是基于哪步证据。few-shot 示例也对应采用 nested schema 格式展示（从 train split 内选，每个示例包含完整 `trajectory_steps` 片段）。

### Step 7: 写 eval-design.md

```yaml
principles:
  - id: <slug>
    criterion: "<蒸馏出的原则>"
    pass: "<具体通过条件>"
    fail: "<具体失败条件>"
    source: distilled-from-labels
    grader:
      type: judge
      path: graders/<slug>.prompt.md

# 校准状态统一写顶层 —— upsert 已有条目或追加
calibration:
  per_judge:
    - target: <slug>
      kind: principle
      tpr: null
      tnr: null
      n_dev: 0
      n_test: 0
      calibrated: false             # 蒸馏完还要校准才能翻 true
      label_source: "human-200 from labels/2026-04-XX (split 15/45/40)"
      notes: "train=30, dev=90, test=80"

next_skills_suggested:
  - skill: calibrate
    reason: "所有蒸馏出的 judge 需要在 dev 集上跑 TPR/TNR 校准，目标 ≥0.8"
  - skill: judge-bundle
    reason: "校准达标后打包成可分发 bundle"

history:
  - at: <ISO>
    by: distill
    change: "从 200 条标签蒸馏 4 条 principle + 生成 judge prompt；split 15/45/40"
    run_dir: runs/distill/<ts>/
```

在 body 追加 "Distill 推导" 节，记录：特征对比表（pass/fail ratio）、用户裁剪痕迹、哪些候选被滤掉以及为什么。

### Step 8: 写 runs/distill/<ts>/report.md

列出：原始标签统计、精读抽样清单、所有候选 principle + 各自的 pass/fail 比例、最终选定的 4 条、split 文件位置。`promotions_to_design:` 列出新加的 principles 条目。

## 产出清单

| 文件 | 内容 |
|---|---|
| `eval-design.md` | `principles:` 命名空间（蒸馏出的，仍 calibrated:false）+ 推导叙事 |
| `graders/<principle>.prompt.md` | 每条 principle 的 judge prompt（含 few-shot） |
| `runs/distill/<ts>/splits.json` | train/dev/test 切分索引 |
| `runs/distill/<ts>/feature-diff.md` | pass/fail 组特征对比表 |
| `runs/distill/<ts>/candidates-filtered.md` | 被过滤掉的候选 principle + 原因 |

**没有 dist/ 产物** —— distill 是中间阶段，最终 `dist/judge-bundle/` 由`calibrate` + `judge-bundle`产出。

## 关键反模式

- **在 few-shot 样本上做校准**。数据泄漏。few-shot 只用 train split；dev/test 用于后续 calibrate。
- **为校准伪造 pass/fail 标签**。ground truth 必须来自人类判断 *或* task harness 自动评测信号（test pass / reward function / db-diff / executable rubric）；LLM 给 LLM 打分会让 TPR/TNR 失去意义。判别准则见 §Step 0 顶部 callout。
- **把 Likert 评分聚合成二元**（"≥4 算 pass"）。蒸馏源头要求标注员给二元判断；模糊转换会引入噪声。
- **一次蒸馏 7+ 条 principle**。实际可操作的就 3-5 条；超过人记不住，也难校准到位（来源：Miller 7±2 工作记忆上限）。
- **跳过对比组阈值检查**（pass 组 ≥70% / fail 组 ≤30%）。低于这个阈值的候选是噪声，保留只会稀释真信号。
- **trajectory 数据只取第一条 user message 当 input**。多轮里用户后续追问含大量上下文，漏掉会让蒸馏的 principle 系统性偏向"开场质量"而非"全程质量"。实证见 deprecated OpenHands 实验：63% 多轮 trace，只取首条让下游 judge accuracy 损失约 15%。修复见 §Step 0.1。
- **多维 reward 强制聚合成单一 pass/fail 再蒸馏**。等于把不同失败模式混进同一组 principle 相互稀释。reward_breakdown 有 N 维就跑 N 遍 distill。修复见 §Step 0.4。
- **用 reward 默认阈值 0.5 而不看分布**。reward 形态可能是双峰（0/1）、连续（0-1）、离散（{0, 0.5, 1}）；不同形态的最优阈值不同——必须先看直方图再定，并把决定写进 `eval-design.md > numeric_thresholds`。修复见 §Step 0.3。
