---
name: prompt-regression
description: >
  当用户改了 prompt（system prompt / RAG answer template / agent step prompt /
  code-review 指令等），想知道 "candidate 比 baseline 变好还是变差、在哪些
  维度上" 时使用。自动读两版 prompt + 样本集 → 从 prompt 内容推导 3-5 条
  axes of comparison → 1 次 confirmation → 对每个 axis 跑 pairwise
  swap-aggregate → 写入 eval-design.md 的 prompt_regression 命名空间和本次
  runs/ 的 report，给出 per-axis winrate + bootstrap 95% CI。适用于一次性
  PR diff 对比，或作为 calibrate 的上游。
---

# Prompt Regression

**你给我两版 prompt 和一组样本，我告诉你 candidate 在每个维度上是更好还是更差。** 不是一个笼统的 winrate —— 这个 skill 的 meta 价值在于**自动从 prompt 内容推导出"该评哪些维度"**。

用户拿到：
1. `eval-design.md` 的 `prompt_regression:` 命名空间填上 3-5 条 axes（可复用）
2. `runs/prompt-regression/<ts>/report.md` 本次对比的一次性快照：per-axis winrate + bootstrap 95% CI + 在每个 axis 上的分歧样本清单

## 输入

- `baseline` prompt：文件路径或字符串（例如 `prompts/v1.txt`）
- `candidate` prompt：同上（例如 `prompts/v2.txt`）
- 样本集：JSONL，每行 `{input: ..., [reference: ...]}` 或目录下同类文件
  - 10-100 条为宜；少于 10 条统计意义不足，本 skill 会警告
- 可选：`target_model` —— 钉死跑 baseline/candidate 的模型版本，不指定默认复用 judge model

## 自动流程

### Step 1: 读两版 prompt + 任务画像

读 baseline 和 candidate，LLM 做一次轻量分类：
- 任务类型：chatbot / RAG answer-gen / code-review / translation / summarization / agent-step / other
- 变更点摘要（diff 级别："新增事实不编造指令" / "语气从正式改为口语"）

### Step 2: 自动推导 3-5 条 axes of comparison

根据任务类型生成候选 axes。例如：
- **chatbot**：回答相关性 / 语气一致 / 不编造事实 / 不过度道歉 / 长度合理
- **RAG answer-gen**：事实忠实度 / 引用正确 / 不越出文档 / 完整性
- **code-review**：发现真 bug 的能力 / 不误报 / 建议可执行 / 语气建设性
- **translation**：准确性 / 风格保留 / 术语一致 / 流畅度

每个 axis 含：
- `id`（slug）
- 一句话描述
- `grader.type`：pairwise（主观维度） / judge（可判对错的）/ rule（可机器检验的，如"长度 ≤ 100 字"） / dynamic-rubric（异质任务，默认 strict-isolation 两阶段：仅看 input 预生成 per-task rubric → 冻结 rubric grader 评分）
- 若 `grader.type=pairwise`，生成一个对比 prompt 模板（标准模式：both 候选并排呈给 judge，要求输出 `{reasoning, verdict: A|B|tie}`）

### Step 3: 为每个 axis 选 grader

默认决策顺序：
1. 可机器检验（长度 / 格式 / 关键词存在）→ `rule`
2. 有 reference answer → `pairwise` vs reference
3. 无 reference、主观 → `pairwise` A/B
4. 任务异质高（每条 input 成功标准不同）→ 触发 `dynamic-rubric` skill 建议（其默认 strict-isolation 模式预生成 per-task rubric，避免单次 CoT 信息泄漏）

### Step 4 【唯一 confirmation】

把推导的 axes 呈给用户：

```
我识别任务类型是 "chatbot system prompt"，推导了 5 条 axes 做对比：

1. 回答相关性         grader: pairwise  (reference-free A/B)
2. 语气一致           grader: pairwise
3. 不编造事实         grader: judge     (判定 candidate 是否含 baseline 没有的
                                        未出现在 input 中的事实)
4. 不过度道歉         grader: rule      (grep "抱歉 / 对不起" 次数)
5. 长度合理           grader: rule      (output 100-500 字)

样本集：50 条（从 samples.jsonl 读取）
估算成本：~100 次 judge 调用（swap-aggregate 每对两次）+ 规则免费

你想：
  (a) 保留全部 5 条 —— 开跑
  (b) 删 / 加某条 —— 告诉我怎么调
  (c) 只跑其中 2 条先看看
```

等用户回答。这是本 skill 的唯一 confirmation。

### Step 5: 跑 baseline + candidate

- 用 `target_model` 对样本集跑 baseline 和 candidate，保存两组输出
- 对每个 axis 的每条样本：
  - **pairwise**：用 `../meta-eval/scripts/judge_runner.py` 的
    `swap_aggregate(items, pairwise_judge_fn)` 跑（已实现"两次交换 A/B
    顺序，不一致记平局"），不做 swap 会有 5-15% 位置偏差虚假胜出
  - **principle-judge**：用 `judge_runner.run_batch(items, judge_fn,
    "runs/prompt-regression/<ts>/verdicts-<axis>.jsonl")` 各自打 pass/fail，
    比较 pass rate delta
  - **rule**：直接跑（不需要 judge_runner），比较 pass rate delta

> 不要在对话里手写并发 / retry / jsonl 写出逻辑。`judge_runner` 是全 repo 共用的批量 judge 骨架，stdout 只打摘要不污染对话上下文。

### Step 6: 聚合 + 统计

- 每个 axis：baseline winrate / candidate winrate / tie rate
- 用 `judge_runner.bootstrap_ci(samples, metric_fn, n_iter=1000)` 算 95% CI（泛型 metric，winrate / pass-rate-delta / 任意标量都能塞）
- Per-axis verdict：better / worse / tied / inconclusive (CI 跨 0.5)

### Step 7: 写 eval-design.md

如果不存在，用 template 初始化。在 front-matter 写入：

```yaml
prompt_regression:
  axes:
    - id: factuality
      description: "candidate 不编造 baseline 没有 / input 中不存在的事实"
      grader:
        type: judge
        path: graders/factuality.prompt.md
    - id: tone_consistency
      ...

next_skills_suggested:
  - skill: calibrate
    reason: "有了 axes 后，用 50 条人工标签校准每个 judge 的 TPR/TNR"
  - skill: dynamic-rubric
    reason: "如果任务异质性极高（每条 input 都要不同标准），按这个升级"

history:
  - at: <ISO>
    by: prompt-regression
    change: "推导 5 条 axes for chatbot task，对比 v1 vs v2"
    run_dir: runs/prompt-regression/<ts>/
```

在 body 追加 "Prompt Regression 推导" 节：**任务画像（task_type）**、axes 推导依据、用户裁剪痕迹。任务画像只是叙事摘要，不进 front-matter。

### Step 8: 写 runs/prompt-regression/<ts>/report.md

用 template 填 `results:`：

```yaml
results:
  baseline: <path>
  candidate: <path>
  n_samples: 50
  per_axis:
    - axis: factuality
      candidate_winrate: 0.62
      ci95: [0.48, 0.75]
      verdict: better
    - axis: tone_consistency
      candidate_winrate: 0.42
      ci95: [0.30, 0.55]
      verdict: inconclusive
    ...

verdict:
  passed: null      # 没有阈值时留空
  notes: "candidate 在 factuality 显著更好；tone 不确定；其它持平"
```

Body 列出分歧样本（每个 axis 输 / 赢得最明显的 3 条），便于人工复核。

## 产出清单

| 文件 | 内容 |
|---|---|
| `eval-design.md` | `prompt_regression:` 命名空间 + 推导叙事（长期复用的 axes 定义） |
| `runs/prompt-regression/<ts>/report.md` | 本次 v1 vs v2 对比快照（per-axis winrate + CI + 分歧样本） |
| `runs/prompt-regression/<ts>/verdicts.jsonl` | 每条样本在每个 axis 上的 judge verdict |
| `runs/prompt-regression/<ts>/outputs_baseline.jsonl` | baseline 的输出 |
| `runs/prompt-regression/<ts>/outputs_candidate.jsonl` | candidate 的输出 |
| `graders/<axis>.prompt.md` / `.py` | 每个 axis 的 grader（长期资产） |

**没有** `dist/` 产物 —— prompt-regression 本身是诊断，结果去向是"人看一眼做上线决策" 或 "calibrate 接手"。

## 关键反模式（prompt 对比特有）

- **不做 swap-and-aggregate**。每对跑两次交换 A/B 顺序，不一致记平局。不做会有 5-15% 虚假胜出。
- **按分别打 1-10 分再减**。用 pairwise 直接比较（"哪个更好"），不要各自打分再减 —— 分数刻度不稳、信息有损。
- **样本 < 10 条**。统计意义不足，bootstrap CI 会非常宽，等于没评。本 skill 会警告；样本 < 5 直接拒跑。
- **用 alias 版本号跑 target_model**。baseline 和 candidate 必须跑在**同一个** 钉死版本上，否则模型版本漂移会污染 prompt 对比。
- **把 axes 当成 principles 直接走 calibration**。axes 是"比较维度"，要装 `distill` 或 `calibrate`把它们转为二元 principle 再校准。

## 和 calibrate 的衔接

这个 skill 的天然下游：
- **`calibrate`**：对每个 axis 的 judge 跑 50 条人工标签 → TPR/TNR →把 axis 提升为"已校准的正式 principle"（写进 `principles:` 命名空间）
