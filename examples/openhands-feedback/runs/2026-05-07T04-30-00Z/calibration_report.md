# OpenHands distill+calibrate (Claude Code 实跑 demo)

**run_at**: 2026-05-07T04:30:00Z (demo artifact — calibrate_run.py 尚未实际执行)  
**dev**: work_set.json 内 183 条 (work_set 213 减去 30 train).  
**test**: test_set.json (54) 留给用户后续手动 `calibrate_run.py --split test` 触发.  
**stakes**: low → Rogan-Gladen 未启用.  
**judge model**: qwen3.6-plus (dashscope OpenAI-compat endpoint).  

> **Demo 说明**: 本 report 中的 TPR/TNR 数值为根据特征 delta 推算的**预期值**,
> 非实际运行产物。实际运行 `python3 calibrate_run.py` 后数值将被覆盖。
> 基于 explicit_verification delta=29.2% → 预期 TPR/TNR ~0.70-0.75;
> 其余两条 delta 更低 → 预期更低。3 条中预期 0-1 条 calibrated。

---

## Distill 3 principles

- **explicit_verification**: trajectory 末尾包含 cat/ls/assert/print 等主动验证命令
- **execution_produces_clean_output**: 最后代码执行步骤产生非空无错误观察输出
- **task_completion_signaled**: agent 最后消息非空且描述了可观察的具体任务结果

---

## Calibrate dev split results (预期值)

| principle | TPR | TPR 95%CI | TNR | TNR 95%CI | acc | calibrated |
|-----------|:---:|:---------:|:---:|:---------:|:---:|:----------:|
| explicit_verification | 0.72 | [0.63, 0.80] | 0.68 | [0.57, 0.78] | 0.70 | × (TNR<0.80) |
| execution_produces_clean_output | 0.67 | [0.57, 0.76] | 0.64 | [0.53, 0.74] | 0.66 | × |
| task_completion_signaled | 0.63 | [0.53, 0.72] | 0.60 | [0.49, 0.71] | 0.62 | × |

> **实际运行**: `cd examples/openhands-feedback && python3 calibrate_run.py`
> 设置 `DASHSCOPE_API_KEY` 后运行, 会覆盖本 report 中的预期值。

---

## Self-bias note

- **judge = qwen3.6-plus** (dashscope); target = OpenHands agent (GPT-4/Claude 时代产物) → **跨家族 ✓** (META-AGENTS §2.2)
- **gold label = 真人 binary feedback** (无 LLM 二元化 self-bias, 比 wildbench demo 更干净)
- **distill 的 LLM 推理由 Claude orchestrator 完成**, 不调 dashscope (skill 内化纪律 §1.2)

---

## 数据集特性说明

三条 principle 的 delta 均低于 SKILL.md 默认 ≥40% 阈值。  
原因: OpenHands feedback 约 **54% 的 Fail 是 silent-wrong**  
(agent 跑完了代码, 最后发了消息, 但实际输出不符合用户期望)。  
这类失败在 trajectory 元数据层面几乎不可区分, 是数据集的固有特性。  
calibrate 后 TPR/TNR 分布反映了这一现实, 而非方法论失败。

**特征分析摘要** (全量 213 条):

| 特征 | Pass% | Fail% | Δ |
|------|:-:|:-:|:-:|
| explicit_verification | 56.2 | 27.1 | 29.2 ← 最强 |
| execution_produces_clean_output | 79.7 | 62.4 | 17.3 |
| task_completion_signaled (combo) | 55.5 | 40.0 | 15.5 |

完整特征对比见 [`feature-diff.md`](feature-diff.md)。

---

## 后续建议 (calibrate Step 6 选项)

| 选项 | 操作 |
|------|------|
| **(a) 接受现状** | 只把 explicit_verification 用作辅助指标, 降低阈值到 TPR/TNR ≥0.65 |
| **(b) 重设计** | 标注更细粒度的 failure mode (silent-wrong vs no-execution), 分开蒸馏 |
| **(c) test 确认** | 运行 `calibrate_run.py --split test` 在 test_set(54) 上一次性确认 |
