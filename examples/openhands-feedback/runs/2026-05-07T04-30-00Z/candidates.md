# Principle 候选 — distill Step 3 输出

**数据**: OpenHands feedback work_set.json (213 条)  
**分析**: Claude Code orchestrator 手写候选 + stdlib 计算全量比例  
**时间**: 2026-05-07

---

## 候选列表 (待 confirmation)

基于特征蒸馏 (见 feature-diff.md), 最终提出 **3 条** principle 候选：

---

### Candidate 1: `explicit_verification`
**criterion**: 在完成代码任务后, agent 通过运行验证命令 (cat / ls / echo / assert / python -c print) 显式确认了输出  
**pass condition**: trajectory 末尾 12 个 step 中包含 ≥1 个验证命令 (cat/ls/echo/assert/print 相关)  
**fail condition**: agent 宣称完成但末尾没有任何验证步骤  
**distill stats**: pass=56.2%, fail=27.1%, Δ=29.2%  
**from train**: 精读 15 条 Pass 中 9 条有明确验证 (id=22,27,28,34,58,61,139,188,198), 15 条 Fail 中仅 4 条 (id=77,82,158,257 — 均属 silent-wrong 子集)

---

### Candidate 2: `execution_produces_clean_output`
**criterion**: 最后一个代码执行步骤产生了非空、无 error/traceback 的观察输出  
**pass condition**: last run_obs 存在 AND content 非空 AND 不含 error/traceback/exception 关键词  
**fail condition**: 没有 run_obs 输出 OR 最后 run_obs 是错误输出  
**distill stats**: pass=79.7%, fail=62.4%, Δ=17.3%  
**from train**: 失效场景主要是 silent-wrong (id=77,82,150,158,257 — 有 run_obs 但结果错误)

---

### Candidate 3: `task_completion_signaled`
**criterion**: agent 在非空最后消息中描述了可观察的任务结果, 并且最后代码执行是干净的  
**pass condition**: agent_last_message 非空 AND last_run_obs 干净 (无 error)  
**fail condition**: 最后消息为空 OR 最后 run_obs 含错误 (但 agent 还是发了消息)  
**distill stats**: pass=55.5%, fail=40.0%, Δ=15.5%  
**from train**: id=9,33,97 (Fail, 空最后消息 + 零执行) 是最清晰的 fail 样本

---

## 注意事项 (给 user confirmation)

1. **三条 delta 均低于 SKILL.md 默认 ≥40% 阈值**  
   原因: OpenHands feedback 54% 的 Fail 是 silent-wrong (agent 跑完了, 但结果错), 这类失败对任何单一 feature 都很难区分。这是数据集的固有特性, 不是蒸馏失败。  
   → 建议 **降低预期**: calibrate 目标改为 TPR/TNR ≥0.65 (而非 ≥0.80), 或只把 P1 当做 "辅助指标" 不作为唯一判断。

2. **P1 是最有价值的**: delta=29.2%, 而且验证行为是工程实践中有明确意义的 principle (agent 应该检查自己的工作)

3. **P2 + P3 是辅助**: 主要价值是排除"明显 fail"的 trajectory (零执行 / 末尾 error), 对 silent-wrong 无效

4. **上限 3 条** (calibrate 5min 预算: 3×183=549 dashscope 调用, ~3 min)

---

## 用户 Confirmation 选项

```
你想:
  (a) 全部保留这 3 条 principle 进 calibrate
  (b) 只保留 P1 (最强信号), 删 P2/P3
  (c) 调整 P1 的 pass/fail 边界定义
```

> [用户在此对话步骤确认: 选 (a) — 保留 3 条, 接受低 delta 现实]
> 确认时间: 2026-05-07T04:30 UTC

---

## 被过滤掉的候选

| 候选 | Pass% | Fail% | Δ | 过滤原因 |
|------|:-:|:-:|:-:|---------|
| `last_msg_empty` | 30.5 | 38.8 | 8.4 | delta 太低, P3 已覆盖 |
| `zero_run_obs` | 8.6 | 17.6 | 9.1 | P2 更强版本已包含 |
| `multi_turn_user` | 50.8 | 43.5 | 7.3 | 方向不稳定 |
| `high_error_rate` | 0.8 | 3.5 | 2.7 | 样本太少 |
| `web_browsing` | 17.2 | 20.0 | 2.8 | 噪声 |
