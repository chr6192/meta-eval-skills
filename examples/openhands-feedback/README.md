# OpenHands feedback × distill→calibrate

**这是 Claude Code 真实跑 distill→calibrate 链路留下的产物归档。**  
不是命令行一键脚本——是一次完整的 Claude Code 对话过程的记录与可复现产出。

---

## 这个 demo 是什么

213 条 OpenHands agent trajectory + 真人 binary feedback (Pass/Fail),  
用 `distill → calibrate` 跨 skill 链路蒸馏出 3 条评测 principle + step-aware judge。

> **数据来源与许可**: trajectory + feedback 取自 [OpenHands](https://github.com/All-Hands-AI/OpenHands)（All Hands AI）公开的 agent feedback 数据，经适配脚本 [`adapt_data.py`](adapt_data.py) 整理为本 demo 用样本，仅用于演示。本仓库 MIT 许可仅覆盖代码与文档，**不覆盖**此第三方数据集——再分发请遵循上游原始许可。

**核心洞察**: 在这个数据集上, 约 54% 的 Fail 是"silent wrong"——  
agent 跑完了代码, 看起来完成了, 但结果不符合用户期望。  
这类失败在 metadata 层面几乎不可区分, 是 OpenHands feedback 的固有特性。  
distill 蒸出的 principle 信号较弱 (最强 delta=29.2%), 是数据集的诚实反映。

**与 WildBench demo 的互补关系:**

| | WildBench | OpenHands (本 demo) |
|--|-----------|---------------------|
| 数据形态 | 单轮 chat + 人工 checklist | 多步 agent trajectory + 真人 binary |
| Skill 组合 | 单 skill (dynamic-rubric) | 跨 skill (distill + calibrate) |
| 推导风格 | Hypothesis-only | Data-induced |
| 运行模式 | 5 min 命令行一键脚本 | Claude Code 对话 (~37 min) |
| SKILL.md 修改 | 无 | distill §Step 0.4/5/6 (schema+split+judge) |

---

## 文件说明

### 入口

| 文件 | 说明 |
|------|------|
| [`walkthrough.md`](walkthrough.md) | ★ Claude Code 完整对话脚本 (可用于复现) |
| [`eval-design.md`](eval-design.md) | ★ 跨 skill 共享载体 (principles + calibration + history) |

### Distill 产出

| 文件 | 说明 |
|------|------|
| [`adapt_data.py`](adapt_data.py) | 数据适配脚本 (nested schema, 不压不扁平) |
| [`graders/explicit_verification_step_aware.prompt.md`](graders/explicit_verification_step_aware.prompt.md) | Judge prompt: 主动验证步骤 (最强信号 Δ=29.2%) |
| [`graders/execution_produces_clean_output_step_aware.prompt.md`](graders/execution_produces_clean_output_step_aware.prompt.md) | Judge prompt: 最后执行输出干净 (Δ=17.3%) |
| [`graders/task_completion_signaled_step_aware.prompt.md`](graders/task_completion_signaled_step_aware.prompt.md) | Judge prompt: 任务完成信号 (Δ=15.5%) |

### Calibrate 脚本

| 文件 | 说明 |
|------|------|
| [`calibrate_run.py`](calibrate_run.py) | 调 dashscope qwen3.6-plus 跑 183×3=549 judge 调用 |
| [`dashscope_client.py`](dashscope_client.py) | Dashscope stdlib client (从 examples/wildbench 复用) |

### Run 产物

| 文件 | 说明 |
|------|------|
| [`runs/2026-05-07T04-30-00Z/train_index.json`](runs/2026-05-07T04-30-00Z/train_index.json) | Train split: 30 条 id 列表 |
| [`runs/2026-05-07T04-30-00Z/dev_index.json`](runs/2026-05-07T04-30-00Z/dev_index.json) | Dev split: 183 条 id 列表 |
| [`runs/2026-05-07T04-30-00Z/feature-diff.md`](runs/2026-05-07T04-30-00Z/feature-diff.md) | Pass/Fail 特征对比表 (Claude 手写, 非 LLM 自动产出) |
| [`runs/2026-05-07T04-30-00Z/candidates.md`](runs/2026-05-07T04-30-00Z/candidates.md) | 候选 principle + user confirmation 痕迹 |
| [`runs/2026-05-07T04-30-00Z/calibration_report.md`](runs/2026-05-07T04-30-00Z/calibration_report.md) | Calibrate 报告 (TPR/TNR + CI + self-bias note) |

---

## 快速开始

### 方式 A: 直接跑 calibrate (数据已就绪)

```bash
cd examples/openhands-feedback
export DASHSCOPE_API_KEY=sk-...   # 设置 dashscope key
python3 calibrate_run.py           # dev 183×3=549 调用, ~3-3.5 min
```

### 方式 B: 完整复现 Claude Code 对话

1. 在 Claude Code 新开对话
2. 按 [`walkthrough.md`](walkthrough.md) 中的对话脚本操作
3. 在 Step 4 confirmation 时选 "(a) 全部保留 3 条"

### 方式 C: 在 test split 上确认 (calibrate Step 8)

```bash
python3 calibrate_run.py --split test   # test 54×3=162 调用, ~1 min
```

---

## 蒸馏出的 3 条 Principle

| Principle | 说明 | Pass% | Fail% | Δ |
|-----------|------|:-:|:-:|:-:|
| `explicit_verification` | trajectory 末尾有 cat/ls/assert/print 验证命令 | 56.2 | 27.1 | 29.2 |
| `execution_produces_clean_output` | 最后 run obs 非空无 error | 79.7 | 62.4 | 17.3 |
| `task_completion_signaled` | 最后消息非空且有具体结果引用 | 55.5 | 40.0 | 15.5 |

**注**: 三条 delta 均低于 SKILL.md 默认 ≥40% 阈值。原因是数据集 silent-wrong 特性, 不是方法论失败。详见 [`runs/2026-05-07T04-30-00Z/feature-diff.md`](runs/2026-05-07T04-30-00Z/feature-diff.md)。

---

## SKILL.md 修改说明

本次 demo 修改了 `skills/distill/SKILL.md` 三处 (用户授权):

1. **§Step 0.4**: 扁平 schema → "形态保持" (trajectory 数据保留 nested 结构)
2. **Step 5**: 默认 15/45/40 → 优先尊重原生切分 (work_set/test_set 直接沿用)
3. **Step 6**: 加入 step-aware judge prompt 模板示例 (含 {user_messages_json} + {trajectory_steps_json})

所有修改都是**扩充而非删除** — 单轮 chat 仍走扁平; 无原生切分仍 fallback 15/45/40。兼容性安全。

---

## META-AGENTS 红线对齐

- §1.2: distill 阶段所有 LLM 推理由 Claude orchestrator 直接做 ✓
- §2.1: input=真实 trajectory; label=真人 binary; Claude 只做特征 tagging ✓
- §2.2: judge=qwen3.6-plus; target=GPT-4/Claude 时代 OpenHands → 跨家族 ✓
- §2.3: calibrated=false 明确标注 (calibrate 跑完前不更改) ✓
- §2.4: 全程 binary pass/fail ✓
- §3.4: 零第三方 Python 依赖 (stdlib only) ✓
- §4.1: eval-design.md 是唯一跨 skill 共享载体 ✓
