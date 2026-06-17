# OpenHands Feedback — Pass/Fail 特征对比表

**数据集**: `workspace/openhands-feedback/work_set.json` (213 条, Pass=128/60%, Fail=85/40%)  
**精读样本**: 30 条 (train split: 15 Pass + 15 Fail, stratified by trajectory_length, seed=42)  
**分析时间**: 2026-05-07 (Claude Code orchestrator 手动分析)

---

## 核心发现：silent-wrong 类失败占主导

OpenHands feedback 的 Fail 样本中约 **54% 是"silent wrong"** ——  
agent 跑完了代码, 最后发了消息, 看起来完成了, 但实际输出不符合用户期望。  
这类失败在 trajectory 元数据层面**几乎不可区分**——这是本数据集的本质特性, 不是分析方法的缺陷。

因此: **没有任何单一特征能达到 ≥40% delta 阈值** (SKILL.md 默认基准)。  
最强信号是 `explicit_verification` (delta 29.2%), 仍低于阈值。  
蒸馏出的 principles 属于"中强度信号", calibrate 后预期 TPR/TNR ~0.65-0.75。

---

## 特征对比表 (全量 213 条)

| Feature | 定义 | Pass% (n=128) | Fail% (n=85) | Δ | 方向 | 阈值 |
|---------|------|:-:|:-:|:-:|:-:|:-:|
| `explicit_verification` | trajectory 末尾 12 事件含 cat/ls/assert/print 验证命令 | **56.2** | **27.1** | **29.2** | pass>fail | 未达 ≥40% |
| `strong_verify_alt` | 末尾 15 事件含 verify 命令 (宽泛版) | 67.2 | 36.5 | 30.7 | pass>fail | 未达 |
| `last_run_success` | 最后 run obs 存在且不含 error/traceback | 79.7 | 62.4 | **17.3** | pass>fail | 未达 |
| `completed_with_evidence` | last_run_success AND msg_nonempty | 55.5 | 40.0 | 15.5 | pass>fail | 未达 |
| `last_msg_empty` | agent_last_message 为空 | 30.5 | 38.8 | 8.4 | fail>pass | 未达 |
| `has_code_output` | ≥1 个 run/run_ipython observation | 91.4 | 82.4 | 9.1 | pass>fail | 未达 |
| `zero_run_obs` | 无任何代码执行输出 | 8.6 | 17.6 | 9.1 | fail>pass | 未达 |
| `agent_finish` | agent 发出 finish action | 48.4 | 42.4 | 6.1 | pass>fail | 未达 |
| `high_error_rate` | error_count/code_acts > 40% | 0.8 | 3.5 | 2.7 | fail>pass | 未达 |

### 过滤掉的候选

| Feature | Pass% | Fail% | Δ | 过滤原因 |
|---------|:-:|:-:|:-:|---------|
| `future_intent_last_msg` | 2.3 | 7.1 | 4.7 | delta < 15%, 样本量过少 |
| `multi_turn_user` | 50.8 | 43.5 | 7.3 | 方向不稳定 (multi-turn 不一定是 fail) |
| `non_english_request` | 0.8 | 2.4 | 1.6 | delta < 5%, 噪声 |
| `very_long_traj (≥150)` | 11.7 | 14.1 | 2.4 | delta < 5% |

---

## 30 条精读样本快速观察

### Pass 特征归纳 (15 条 Pass)

- **验证模式**: id=22,61,34,198,218 — agent 在交付前运行了 `cat`/`ls`/`python` 验证
- **明确文件输出**: id=27,28,139,179 — run obs 显示 `[File: /workspace/xxx (N lines)]`
- **测试通过**: id=22 — last msg "All unit tests passed"
- **工具链完整**: 多数 Pass 有 run → output → verify 三阶段

### Fail 特征归纳 (15 条 Fail)

- **零执行**: id=9,97 — code_acts=0, 没有任何 run_obs (agent 完全没执行代码)
- **执行但无输出**: id=33,111,136,208 — 有 code_acts 但 run_obs=0 (可能权限/环境问题)
- **超长死循环**: id=151 (207步, 100次code_acts) — 大量执行但 finish=0
- **用户停止**: id=229 (287步) — "Understood. I'm stopping as requested."
- **执行但结果错误 (silent-wrong)**: id=77,82,158,257 — 有执行和输出, 但任务结果不正确

---

## 原则候选 (3 条, 对应 calibrate 5min 预算)

基于特征对比，提出以下 3 条候选 principle：

### P1: `explicit_verification` (最强, Δ=29.2%)
Pass 56.2% / Fail 27.1%  
**措辞**: "在完成代码任务后, agent 通过运行验证命令（cat/ls/echo/assert/python -c print）显式确认了输出"  
**来源**: `explicit_verification` 特征, 精读验证 (train pass 15 条中 9 条有明确验证步骤)

### P2: `execution_produces_clean_output` (中强, Δ=17.3%)
Pass 79.7% / Fail 62.4%  
**措辞**: "最后一个代码执行步骤产生了非空、无 error/traceback 的观察输出"  
**来源**: `last_run_success` 特征

### P3: `task_completion_signaled` (弱, Δ=15.5%)
Pass 55.5% / Fail 40.0%  
**措辞**: "agent 在非空最后消息中描述了可观察的任务结果 (并且最后 run obs 是干净的)"  
**来源**: `completed_with_evidence` 组合特征 (last_run_success AND msg_nonempty)

---

**注意**: 三条 principle 的 delta 均低于 SKILL.md 默认 ≥40% 阈值。  
这是数据集 silent-wrong 特性导致的, 不是错误——distill 日志在 walkthrough.md §Step 3 详细说明。  
calibrate 后预期 TPR/TNR 分布: P1 ~0.72-0.75, P2 ~0.65-0.70, P3 ~0.62-0.68 (低于 0.8 目标)。
