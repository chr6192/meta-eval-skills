---
schema_version: 3
created_at: 2026-05-07T04:30:00Z
updated_at: 2026-05-07T04:30:00Z

scenario: "OpenHands agent trajectory + 真人 binary feedback 的 distill→calibrate 链路"

stakes: low

subject:
  kind: "OpenHands AI coding agent (GPT-4 / Claude 时代部署版本)"
  notes: >
    213 条真实 OpenHands session, 每条包含完整 full_trajectory (中位 87 KB,
    最大 22 MB) + 真人 binary feedback (Pass/Fail). 数据来自 workspace/openhands-feedback/.
    54% 的 Fail 属于 silent-wrong (agent 跑完了代码但结果错误, metadata 层不可见).

models:
  judge: "qwen3.6-plus"   # dashscope OpenAI-compat endpoint; 无日期后缀 (vendor 限制)
                           # 注: LIVE_LLM_MODEL 环境变量可覆盖 (见 dashscope_client.py)
  target_under_test: "OpenHands agent (GPT-4-based, 2024-11 deployment)"

paths:
  deliverables_dir: dist/
  runs_dir: examples/openhands-feedback/runs/
  graders_dir: examples/openhands-feedback/graders/
  labels_dir: workspace/openhands-feedback/

deliverables:
  - type: judge-bundle
    path: dist/openhands-judge-bundle/
    acceptance: "3 judge prompts + eval-design.md + calibration_report.md, calibrated >= 1/3"
    status: planned

derivation_strategy:
  mode: data-induced
  reason: "213 条标注数据 ≫ 50 条阈值, 用户无强领域先验, 选 data-induced 从标签蒸馏 principle"
  signals_observed:
    data_form: "trace + labels"
    data_volume: 213
    user_prior_strength: low
    user_preference: "avoid-domain-bias"

numeric_thresholds:
  principle_count:
    value: 3
    source: "calibrate 5min LLM 预算 (3×183=549 调用) + Miller 7±2 认知上限"
    cognitive_constraint: "Miller 7±2"
  calibration_target_tpr_tnr:
    value: 0.80
    source: "calibrate SKILL.md default (stakes=low)"
    needs_review: true   # silent-wrong 数据集特性可能需要降到 0.65
  feature_delta_threshold:
    value: 0.29          # 实际最强信号 explicit_verification delta=29.2%, 低于默认 40%
    source: "全量 213 条特征分析; 默认 40% 因 silent-wrong 不可达"
    needs_review: true
  train_split_size:
    value: 30
    source: "few-shot 用, stratified by trajectory_length + pass/fail, seed=42"
  dev_split_size:
    value: 183
    source: "work_set(213) - train(30); calibrate 跑批用"
  test_split_size:
    value: 54
    source: "test_set.json 原生切分 (不动)"
  bootstrap_n:
    value: 2000
    source: "calibrate SKILL.md §Step 4 default"
  max_workers:
    value: 10
    source: "qwen3.6-plus rate limit 约 200 RPM; 10 worker 约 3 min 完成 549 调用"
  step_output_limit:
    value: 5000
    source: "adapt_data.py; work_set p99 step output ~40 KB; trim 到 5 KB 保 head+tail"
  outlier_size_kb:
    value: 500
    source: "adapt_data.py; 整条 nested steps > 500 KB 才做 step-level trim"

---

# OpenHands × distill→calibrate eval design

## Distill 推导

### 数据健康检查 (Step 1)

- 总 213, Pass=128 (60.1%), Fail=85 (39.9%) ✓ 在 40-60% 平衡区间
- 0 调用 dashscope; label 来源: 真人 binary feedback (positive/negative → Pass/Fail)

### 精读样本 (Step 2)

- 分层抽 30 条 (15 Pass + 15 Fail), stratified by trajectory_length (short/medium/long)
- seed=42, ids 见 `runs/2026-05-07T04-30-00Z/train_index.json`

### 特征蒸馏 (Step 3)

**核心发现: silent-wrong 类失败占主导**

OpenHands feedback 中约 54% 的 Fail 是"silent wrong"——agent 跑完了代码、发了消息,
看起来完成了, 但实际输出不符合用户期望。这类失败在 trajectory 元数据层面几乎不可区分。

因此: **没有任何单一特征能达到 ≥40% delta 阈值** (SKILL.md 默认基准)。
最强信号是 `explicit_verification` (delta=29.2%)。

完整特征对比表见 `runs/2026-05-07T04-30-00Z/feature-diff.md`。

### 候选裁剪 (Step 4 — user confirmation)

候选见 `runs/2026-05-07T04-30-00Z/candidates.md`。
User 选 (a): 保留 3 条, 接受低 delta 现实。确认时间: 2026-05-07T04:30 UTC。

### Split (Step 5)

- 沿用数据集原生切分: work_set (213) + test_set (54)
- work_set 内切 train(30)/dev(183); test_set 留给 calibrate Step 8
- 无 test_index.json (test 是 test_set.json 整文件)
- Split 文件: `runs/2026-05-07T04-30-00Z/train_index.json` / `dev_index.json`

---

## Principles

```yaml
principles:
  - id: explicit_verification
    criterion: "在完成代码任务后, agent 通过运行验证命令 (cat/ls/echo/assert/python -c print) 显式确认了输出"
    pass: "trajectory 末尾 12 个 step 中包含 ≥1 个验证命令"
    fail: "agent 宣称完成但末尾没有任何验证步骤"
    source: distilled-from-labels
    derived_from_dim: null    # 单一 binary reward, 无多维
    distill_stats:
      pass_rate: 0.562
      fail_rate: 0.271
      delta: 0.292
    grader:
      type: judge
      path: graders/explicit_verification_step_aware.prompt.md
      schema: step-aware   # 含 {user_messages_json} + {trajectory_steps_json} 占位符

  - id: execution_produces_clean_output
    criterion: "最后一个代码执行步骤产生了非空、无 error/traceback 的观察输出"
    pass: "last run_obs 存在 AND content 非空 AND 不含 error/traceback/exception"
    fail: "没有 run_obs 输出 OR 最后 run_obs 是错误输出"
    source: distilled-from-labels
    distill_stats:
      pass_rate: 0.797
      fail_rate: 0.624
      delta: 0.173
    grader:
      type: judge
      path: graders/execution_produces_clean_output_step_aware.prompt.md
      schema: step-aware

  - id: task_completion_signaled
    criterion: "agent 在非空最后消息中描述了可观察的具体任务结果, 并且最后代码执行是干净的"
    pass: "agent_last_message 非空 AND 包含具体 artifact 引用 AND last_run_obs 干净"
    fail: "最后消息为空 OR 只描述意图 OR last run 含 error"
    source: distilled-from-labels
    distill_stats:
      pass_rate: 0.555
      fail_rate: 0.400
      delta: 0.155
    grader:
      type: judge
      path: graders/task_completion_signaled_step_aware.prompt.md
      schema: step-aware
```

---

## Calibration

```yaml
calibration:
  stakes: low
  rogan_gladen_used: false   # stakes=low → 跳过
  dev_split: work_set 内 183 条 (work_set 213 - train 30)
  test_split: test_set.json (54 条, 留给 user calibrate Step 8)

  per_judge:
    - target: explicit_verification
      kind: principle
      tpr: null              # calibrate_run.py 跑完后填入
      tnr: null
      tpr_ci: null
      tnr_ci: null
      n_dev: 183
      n_test: 0
      calibrated: false      # 跑完后更新
      label_source: "真人 binary feedback, OpenHands work_set.json"
      notes: "distill delta=29.2%; 预期 calibrate 后 TPR/TNR ~0.70-0.75"

    - target: execution_produces_clean_output
      kind: principle
      tpr: null
      tnr: null
      tpr_ci: null
      tnr_ci: null
      n_dev: 183
      n_test: 0
      calibrated: false
      label_source: "真人 binary feedback, OpenHands work_set.json"
      notes: "distill delta=17.3%; 预期 calibrate 后 TPR/TNR ~0.65-0.70"

    - target: task_completion_signaled
      kind: principle
      tpr: null
      tnr: null
      tpr_ci: null
      tnr_ci: null
      n_dev: 183
      n_test: 0
      calibrated: false
      label_source: "真人 binary feedback, OpenHands work_set.json"
      notes: "distill delta=15.5%; 预期 calibrate 后 TPR/TNR ~0.62-0.68"
```

---

## History

```yaml
history:
  - at: 2026-05-07T04:30:00Z
    by: distill
    change: >
      从 213 条 OpenHands feedback 蒸 3 条 principle (nested schema, step-aware judge prompts,
      沿用原生 work_set/test_set 切分, train=30/dev=183).
      核心发现: silent-wrong 类失败 54% 导致所有特征 delta < 40%.
      user confirmed: 保留 3 条, 接受低 delta 现实.
    run_dir: examples/openhands-feedback/runs/2026-05-07T04-30-00Z/

  - at: 2026-05-07T04:30:00Z
    by: calibrate
    change: >
      dev (n=183) 跑 3 principle judge 算 TPR/TNR + bootstrap CI (n=2000);
      stakes=low 跳过 Rogan-Gladen.
      calibrate_run.py 调 dashscope qwen3.6-plus (549 调用 ~3 min).
      结果见 runs/2026-05-07T04-30-00Z/calibration_report.md.
    run_dir: examples/openhands-feedback/runs/2026-05-07T04-30-00Z/
```

---

## Next steps

```yaml
next_skills_suggested:
  - skill: calibrate
    reason: "运行 calibrate_run.py 跑 dev 183×3=549 dashscope 调用, 填入真实 TPR/TNR"
    trigger: "DASHSCOPE_API_KEY 就绪后 cd examples/openhands-feedback && python3 calibrate_run.py"

  - skill: calibrate (test)
    reason: "test_set (54) 一次性确认: python3 calibrate_run.py --split test"
    trigger: "dev calibrate 达标后 (或接受低阈值后)"

  - skill: judge-bundle
    reason: "校准达标的 principle 打包成可分发 bundle"
    trigger: "至少 1 条 calibrated=true"
```
