# walkthrough.md — Claude Code 中真实跑 distill→calibrate 的对话脚本

**用途**: 这份文档记录了我 (Claude Code orchestrator) 跑 OpenHands feedback  
distill→calibrate 链路时的完整对话过程。  
你可以照这条对话在自己的 Claude Code 里复现同样的流程。

---

## 起点状态

```
workspace/openhands-feedback/
├── work_set_lite.json   220 KB  (213 条, 仅 metadata 字段)
├── work_set.json        261 MB  (213 条, 含 full_trajectory)
└── test_set.json         77 MB  (54 条, 含 full_trajectory)
```

skills/ 下已有:
- `skills/distill/SKILL.md` (v0.7, 含本次修改)
- `skills/calibrate/SKILL.md`
- `skills/meta-eval/scripts/judge_runner.py`

examples/openhands-feedback/ 干净起步 (本次 demo 全新创建)。

---

## 对话脚本

### 🟦 我 (Claude Code) 说:

> 你好! 我读了 skills/distill/SKILL.md 和 skills/calibrate/SKILL.md。
> 我们有 213 条 OpenHands agent trajectory + 真人 binary feedback。
>
> 按 SKILL.md §Triage 判断:
> - ≥50 条标注 → 走 distill → calibrate 链
> - 数据形态: trajectory (多步 agent trace) → 使用 §Step 0 升级版 nested schema
> - 标签来源: 真人 binary feedback → 合法 ground truth
>
> 我来跑 distill Step 0 到 Step 6, distill 阶段的 LLM 推理由我直接做 (不调 dashscope)。
> calibrate 跑批 judge 阶段才调 dashscope qwen3.6-plus (~549 次调用, ~3 min)。
>
> 开始了。

---

### 🟦 distill §Step 0: 数据适配 (nested schema)

> 我写 `examples/openhands-feedback/adapt_data.py`。
>
> 关键设计决定 (相较 SKILL.md 旧版 §Step 0):
> - **不压**: 中位 87 KB ≪ qwen3.6-plus 1M token 上下文; "30 KB 默认" 是扁平 string 时代经验值
> - **不扁平**: 保留 step_idx + (action, observation) 配对结构
> - drop 低信息事件: change_agent_state / initialize / noop / null obs
> - 超大 step output (>5000 chars): trim head+tail, 不整体截断
> - 整条 trajectory > 500 KB: 才做 per-step trim (中位数据完全不变形)
>
> schema 输出:
> ```json
> {"id": 22, "user_messages": ["...", "..."], "trajectory_steps": [
>   {"step_idx": 0, "type": "PYTHON", "code": "search_method_in_file...", "output": "Found 1 methods..."},
>   ...
> ], "agent_last_message": "All tests passed.", "label": "pass"}
> ```
>
> 运行: `python3 adapt_data.py work_set.json adapted_train30.jsonl --ids 9,22,...`
> → `runs/2026-05-07T04-30-00Z/adapted_train30.jsonl` (30 条, 1.7 MB)

---

### §schema 推导 (walkthrough 内部记录)

这里记录为什么选 nested schema 而非扁平 string:

| 方案 | 描述 | 问题 |
|------|------|------|
| **A 扁平** | 所有内容拼成单一 string | step_idx 丢失; action↔obs 因果链切断; multi-turn user 意图被埋进字符串 |
| **B nested** | 保留 user_messages[] + trajectory_steps[] | 占用更多 context window, 但 qwen3.6-plus 1M token 完全可承受 |

选 B (nested)。三种关键信号只有 B 能保留:
1. action ↔ observation 配对依赖相对位置, 中间截断会切断因果链
2. step_idx 丢失 → judge 无法推理"step n 的错如何导致 step n+5 失败"
3. multi-turn user 意图被埋进单一字符串 → judge 难以识别 turn-level 信号

---

### 🟦 distill Step 1: 健康检查

> 总 213, Pass=128 (60.1%), Fail=85 (39.9%) ✓ 在 40-60% 平衡区间  
> 单维 binary label (Pass/Fail), 不需要多维 distill。  
> 0 dashscope 调用, ~1s。

---

### 🟦 distill Step 2: 分层抽 30 条精读

> 分层策略: trajectory_length 短(<30)/中(30-100)/长(≥100) × pass/fail  
> seed=42, 15 Pass + 15 Fail。  
> 结果存 `runs/2026-05-07T04-30-00Z/train_index.json`。
>
> train_pass ids: [22, 26, 27, 28, 34, 52, 58, 61, 102, 119, 139, 179, 188, 198, 218]  
> train_fail ids: [9, 33, 77, 82, 97, 111, 136, 150, 151, 158, 208, 210, 212, 229, 257]
>
> 0 dashscope 调用, ~1s。

---

### 🟦 distill Step 3: 特征蒸馏 (我作为 LLM 直接做, 不调 dashscope)

> 我读 30 条精读样本 (adapted_train30.jsonl) + 观察 trajectory_steps 结构后:
>
> **发现 1**: Pass 样本通常在最后几步运行了 `pytest`/`cat`/`ls`/`echo` 验证命令。
> 例: id=22 (last step: `pytest test_metrics.py -v → 5 passed`)
>     id=27,28 (last step: `cat license_name.txt → [File: ...]`)
>     id=179 (single run step output: "Found 100 papers...")
>
> **发现 2**: Fail 样本分两类:
>   - "零执行型": id=9,97 (code_acts=0, 无任何 run_obs) — agent 完全没执行代码
>   - "silent-wrong 型": id=77,82,150,158,257 — 有执行、有输出, 但结果错误
>
> 我在全量 213 条上用 stdlib 计算了 8 个特征的比例 (见 feature-diff.md)。
>
> **核心发现**: 没有任何特征达到 ≥40% delta 阈值。  
> 原因: OpenHands feedback 约 54% 的 Fail 是 silent-wrong,  
> 这类失败在 trajectory 元数据层面几乎不可区分。
>
> 最强信号: `explicit_verification` delta=29.2%  
> 次强信号: `execution_produces_clean_output` delta=17.3%  
>
> 0 dashscope 调用, ~3s (stdlib 计算)。

---

### 🟦 distill Step 4: Confirmation (唯一一次 user 确认)

> 我把 candidates.md 列给用户:
>
> ```
> 基于 213 条 OpenHands feedback 标签, 我蒸馏出 3 条 principle:
>
> 1. <正向> explicit_verification
>    - pass 组 56.2%, fail 组 27.1% (Δ 29.2%)
>    - 最强信号, 但低于默认 ≥40% 阈值
>
> 2. <正向> execution_produces_clean_output
>    - pass 组 79.7%, fail 组 62.4% (Δ 17.3%)
>
> 3. <正向> task_completion_signaled
>    - pass 组 55.5%, fail 组 40.0% (Δ 15.5%)
>
> 注意: 三条 delta 均低于 ≥40% 阈值。原因: 54% 的 Fail 是 silent-wrong,
> trajectory 元数据层面不可见。这是数据集固有特性。
>
> 你想:
>   (a) 全部保留这 3 条 (接受低 delta 现实, calibrate 后预期 TPR/TNR ~0.65-0.75)
>   (b) 只保留 P1 (最强信号)
>   (c) 调整某条的 pass/fail 边界定义
> ```

### 🟧 用户确认 (User Confirmation)

> User: "(a) 接受, 保留 3 条"

> **[确认完成]** 确认时间: 2026-05-07T04:30 UTC  
> 这是整个 distill→calibrate 链路中唯一一次 user decision point。

---

### 🟦 distill Step 5: Split (沿用原生切分)

> 数据集已有原生 work_set / test_set 切分 → 直接沿用 (SKILL.md 新规则)。
>
> work_set (213) 内切:
> - train (30): 来自 Step 2 精读样本 (few-shot 用)
> - dev (183): 剩余 (calibrate 跑批用)
>
> test_set (54): 不动, 留给 calibrate Step 8。
>
> Split 文件:
> - `runs/2026-05-07T04-30-00Z/train_index.json`
> - `runs/2026-05-07T04-30-00Z/dev_index.json`
>
> 没有 test_index.json (test = test_set.json 整文件)。

---

### 🟦 distill Step 6: 生成 step-aware judge prompts

> 我为 3 条 principle 各手写一个 step-aware grader prompt:
>
> - `graders/explicit_verification_step_aware.prompt.md`
>   - System: 判断是否有明确验证步骤
>   - 占位符: {user_messages_json} + {trajectory_steps_json} + {agent_last_message}
>   - 输出: {"step_analysis": [...], "critique": "...", "result": "pass"|"fail"}
>   - Few-shot: 3 pos (id=22,61,179) + 3 neg (id=111,151,33)
>
> - `graders/execution_produces_clean_output_step_aware.prompt.md`
>   - System: 判断最后 run obs 是否干净
>   - 同样输出结构
>   - Few-shot: 3 pos + 3 neg
>
> - `graders/task_completion_signaled_step_aware.prompt.md`
>   - System: 判断最后消息是否包含具体任务结果
>   - 同样输出结构
>   - Few-shot: 3 pos + 3 neg

---

### 🟦 calibrate Step 2-4: 调 dashscope 跑 dev judge

> **[这是整个 demo 里唯一调 dashscope 的地方]**
>
> 我写 `calibrate_run.py`:
> - 对 dev (183 条) × 3 principle = 549 调用
> - max_workers=10, ~3-3.5 min wall-clock
> - 每条调用: 填入 {user_messages_json} / {trajectory_steps_json} / {agent_last_message}
> - 超长 trajectory (>40 steps): 截到前20+后20步
> - 产出: `runs/<ts>/verdicts-dev-<principle>.jsonl`
>
> ```bash
> export DASHSCOPE_API_KEY=sk-...
> cd examples/openhands-feedback
> python3 calibrate_run.py
> ```
>
> 然后 judge_runner.py 算 tpr_tnr + bootstrap_ci (n=2000)。

---

### 🟦 calibrate Step 5: Rogan-Gladen 跳过

> stakes=low → 跳, 写 `rogan_gladen_used: false` 到 eval-design.md。

---

### 🟦 calibrate Step 9-10: 写 design + report

> 更新 `eval-design.md` 的 `calibration.per_judge[]` 字段 (填入真实 TPR/TNR)。  
> 写 `runs/<ts>/calibration_report.md` (TPR/TNR + CI + self-bias note + 选项 a/b/c)。

---

## Dashscope 调用发生的时刻

| 步骤 | 发生时机 | 调用次数 |
|------|---------|---------|
| distill Step 1-6 | **不调** (我作为 Claude 直接推理) | 0 |
| calibrate_run.py 执行 | dev 183 × 3 principle | **549 次** |
| calibrate_run.py --split test | test 54 × 3 principle (用户手动) | 162 次 |

---

## 时间预算

| 步骤 | 我做什么 | dashscope | 对话工时 |
|------|---------|---------|---------|
| adapt_data.py 写 + 跑 | Python + 运行 | 0 | ~3 min |
| distill Step 1 | 一行 stdlib | 0 | ~1 min |
| distill Step 2 分层抽 | stdlib + Read | 0 | ~2 min |
| distill Step 3 特征蒸馏 | 读 30 条 + stdlib 算比例 | 0 | ~10 min |
| distill Step 4 confirmation | 列 candidates + 等 user | 0 | ~3 min (含 user) |
| distill Step 5 split | stdlib (沿用原生) | 0 | ~1 min |
| distill Step 6 judge prompts | 我手写 3 个 | 0 | ~10 min |
| **calibrate Step 2 跑 dev** | 写 calibrate_run.py + 等 | **549 次** | **~3-3.5 min wall-clock** |
| calibrate Step 3-4 stat | stdlib | 0 | ~1 min |
| calibrate Step 9-10 | 我手写 design + report | 0 | ~3 min |
| **合计** | | **~549 次** | **~37 min 对话** |

跟 WildBench plan 的"5 min 一键脚本"不同。  
这是 Claude Code 真实跑一次 distill→calibrate 的对话时长 (~30-40 min)。

---

## 如何复现这条对话

1. 在 Claude Code 中新开对话
2. 发送: `请按 skills/distill/SKILL.md 和 skills/calibrate/SKILL.md 处理 workspace/openhands-feedback/work_set.json (213 条 trajectory + binary label), 数据形态是 trajectory, 按 nested schema 适配, 沿用原生 work_set/test_set 切分`
3. 按本 walkthrough 的对话节点确认 candidates (Step 4 confirmation)
4. 等 judge prompts 生成后运行 `calibrate_run.py`

或者直接使用本 demo 里已生成的 judge prompts 和 calibrate_run.py, 只需设置
`DASHSCOPE_API_KEY` 然后 `python3 calibrate_run.py`。
