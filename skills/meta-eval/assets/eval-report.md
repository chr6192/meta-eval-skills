---
# 一次 skill 运行的快照。一次运行一份，存 runs/<phase>/<timestamp>/。
# 不污染长期的 eval-design.md —— 那份只装"值得长期沉淀的发现"。

kind: run-report
schema_version: 1

# 指回长期 design（相对路径）
design_ref: ../../eval-design.md

# 这次是哪个 skill 跑的（用 plugin 真实 skill name，kebab-case）
produced_by: "meta-eval-<name>"
started_at: <ISO>
completed_at: <ISO>
run_dir: runs/<phase>/<timestamp>/

# 这次用了什么输入 / 模型 / grader
inputs:
  data: "<e.g. traces/*.jsonl (n=200) | samples.jsonl | baseline.txt + candidate.txt>"
  models:
    judge: "<pinned version>"
    # target_under_test: ...
    # attacker: ...
  graders: [graders/x.prompt.md, graders/y.py]

# 这次的结果（结构由 skill 自己决定，不强制 schema）
results:
  # 示例 — agent-triage:
  #   failure_clusters: [{id, size, exemplars, preview}, ...]
  # 示例 — prompt-regression:
  #   per_axis: [{axis, winrate_a_over_b, ci95}, ...]
  # 示例 — calibrate:
  #   per_judge: [{principle, tpr, tnr, n, confusion}, ...]

# 如果这次跑发现了"值得沉淀到 design 的东西"，列在这里。
# skill 跑完会依照本段向 eval-design.md 追加内容 + 追一条 history。
# 没有值得沉淀的就留空 —— 不是每次跑都要 promote。
promotions_to_design:
  - target_section: "<e.g. agent_triage.failure_modes>"
    content: "<要追加到 design 的具体内容>"
    reason: "<为什么值得沉淀>"

# 是否达标（供下游读取）
verdict:
  passed: null          # true | false | null（不适用）
  notes: "<one-liner，如阈值对比结果>"
---

# Run Report: <skill> @ <timestamp>

## 这次跑了什么

<一段话：输入来自哪、跑了哪些 grader、主要目的>

## 关键发现（1-3 条）

- <finding 1>
- <finding 2>

## 详细数据

<表格 / 图 / 指向 run_dir 下具体文件的链接>

## 是否沉淀到 design

- <列出 promotions_to_design 里的条目，或写 "none — 仅作为一次性结果"。>

## 过程产物清单（在 run_dir 下）

- `verdicts.jsonl` — 每条样本的原始 verdict
- `judge_raw/` — judge 的完整原始回复
- `analysis.md` — 分歧样本、边界样本列表
- `<其它>`

## 复跑指令

```bash
<让用户完全复现本次运行的命令>
```
