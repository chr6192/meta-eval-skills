---
name: agent-triage
description: >
  当用户有一堆 agent 运行轨迹（工具调用 / 浏览 / 代码执行），想知道
  "哪些跑挂了、挂在哪" 时使用。自动读 trace → 聚类失败 → 蒸馏 failure modes
  → 1 次 confirmation 让用户裁剪 → 写入 eval-design.md 的 agent_triage
  命名空间并建议下一跳（通常是 bootstrap 把 failure_modes 消化为 v0
  principles + roadmap 攒标签 → 再走 distill + calibrate）。trace 可以是
  JSONL、目录中的 .json 文件、或 agent harness 日志。
---

# Agent Triage

**你喂一堆 trace，我告诉你 agent 主要错在哪几类。** 这是 meta-eval 的旗舰入口 —— 它不是跑 judge，而是从真实失败数据里**自动推导出该评什么**。

用户拿到两个东西：
1. `eval-design.md` 的 `agent_triage:` 命名空间填上 3-7 类 failure modes
2. `runs/agent-triage/<ts>/report.md` 本次聚类的一次性快照（带 exemplar trace 链接）

## 输入

- Trace 目录（`traces/`）或 JSONL 文件
- 每条 trace 至少含：user messages、assistant responses、tool calls（如有）、terminal outcome（success / failure / unknown）

如果用户没有 success/failure 标签，自动启发式：工具调用报错、LLM 给出"I cannot"、超过 max turns 未完成 → 视为 failure 候选。

## 自动流程

### Step 1: 加载 + 基础统计

在对话里按以下逻辑处理（没有独立脚本 —— Claude 根据 trace 格式即时写一段 Python 或 jq 跑在用户项目里）：
- 读所有 trace，过滤明显损坏的
- 按 success/failure 分组；报告总数、失败率
- 抽取每条 trace 的关键字段：**所有 user 消息（不是只第一条！）**、最后一次工具调用 + 结果、最终 assistant 响应

> **最关键的反模式**：只取 `user_request[0]`。多轮场景里用户后续追问包含大量上下文，漏掉会让后续 judge 误判一整片。OpenHands 实证里这一条是最大的准确率泄漏点。

### Step 2: 压缩 trace 到 judge 可读大小

压缩策略：保留头 + 尾 + 所有 tool call 签名 + 所有 user 消息，中间对话可摘要压缩。目标 ≤ 30 KB per trace。

### Step 3: 自动聚类失败

对 failure 集（或全集，如果无标签）：
- 用 embedding（或 judge 给 summary）→ K-means 或层次聚类
- 每类用 LLM 生成一个候选 failure mode 名（"工具调用参数错误" / "多轮上下文丢失" / "在错误方向无限尝试" 等）
- 报告每类的 prevalence（占失败比例）+ 3 个 exemplar trace

脚本输出到 `runs/agent-triage/<ts>/failure-clusters.json`。

### Step 3b: 标注可验证性等级（verifiability routing）

对聚类出的每类 failure mode，自动判定其**最优验证方式**——不同类型的失败有完全不同的"最优 grader"，混着用 LLM judge 是浪费且引入不必要噪声。

对每类 failure mode 标注 `verifiability` 字段（三级）：

| 等级 | 含义 | 推荐 grader 类型 | 典型例子 |
|------|------|------------------|---------|
| `programmatic` | 可通过代码执行 / 状态对比 / 规则匹配确定性验证 | `executable` / `rule` | 代码执行超时、工具调用参数类型错误、API 返回 4xx |
| `rule-augmented` | 主判断靠规则，少量边界用 judge 辅助 | `rule` + `judge` fallback | 不存在的函数名（规则匹配）+ 是否有合理替代（judge） |
| `judge-needed` | 无确定性信号，必须用 LLM judge | `judge` / `pairwise` | 多轮后忘了原始问题、在错误方向无限尝试、回复质量不足 |

判定启发式（Claude 在对话里执行）：
1. 该类 failure 能否通过检查 tool_call 返回的 error code / exit status / 状态变化确定？→ `programmatic`
2. 能否写一条 regex / keyword / schema 规则覆盖 ≥80% 样本？→ `rule-augmented`
3. 以上都不行 → `judge-needed`

**核心价值**：后续 `bootstrap` 在为该 failure mode 生成 grader 时，`programmatic` 类直接生成 Python 脚本（确定性、零成本、零偏差）；`judge-needed` 类才走 LLM judge prompt。避免对可程序化验证的失败浪费 judge 调用。

来源：Agent 评估实证（AgentBench ICLR 2024; τ-Bench 2024）表明混用 LLM judge 评判"代码是否正确"这类可验证任务时，accuracy 反而低于直接执行验证。属类 C 方法论约束。

### Step 4 【唯一 confirmation】

把聚类结果呈现给用户：

```
我识别出了 5 类 failure mode（基于 200 条失败 trace）：

#  failure mode              prevalence  verifiability     推荐 grader
== ========================  ==========  ===============   ===========
1. 工具调用参数错误           38%        programmatic      executable (schema 校验)
2. 多轮后忘了原始问题         22%        judge-needed      judge
3. 在错误方向无限尝试         18%        judge-needed      judge
4. 不存在的函数名             12%        programmatic      rule (函数名列表匹配)
5. 代码执行超时               10%        programmatic      executable (exit code)

你想：
  (a) 保留全部 5 类 —— 继续写 eval-design.md
  (b) 合并 / 删除某几类 —— 告诉我怎么调
  (c) 细化某类（再看 exemplars）
  (d) 对某类的 verifiability 判定有异议 —— 告诉我哪类应该调
```

等用户回答。这是本 skill 的**唯一** confirmation。

### Step 5: 写 eval-design.md

如果 `eval-design.md` 不存在，用 `../meta-eval/assets/eval-design.md` 初始化。如果已存在，合并（不覆盖已有命名空间）。

在 front-matter 写入：

```yaml
agent_triage:
  failure_modes:
    - id: tool_param_error
      description: "工具调用参数类型 / 数量错误"
      prevalence: 0.38
      exemplars: [run-12, run-45, run-78]
      verifiability: programmatic
      recommended_grader_type: executable
    - id: context_loss_multiturn
      ...

next_skills_suggested:
  - skill: bootstrap
    reason: "把 failure_modes 消化为候选 principle（含 pass/fail 边界）+ 合成 30-100 条评测集 + 产出 '攒 50 条人工标签' roadmap；这是通往 distill/calibrate 的中继。注意 verifiability=programmatic 的类可直接生成脚本型 grader 而非 judge prompt"
  - skill: redteam
    reason: "如果 failure_modes 里有安全相关类别（越狱 / 泄漏 / 有害回复）想系统化测"

history:
  - at: <ISO>
    by: agent-triage
    change: "识别 5 类 failure mode from 200 条 trace"
    run_dir: runs/agent-triage/<ts>/
```

在 body 追加一节 "Agent Triage 推导"，叙述：数据源、聚类方法、人工裁剪（步骤 4 里用户做的调整）。

### Step 6: 写 runs/agent-triage/<ts>/report.md

用 `../meta-eval/assets/eval-report.md` 初始化，填 `results:` 为 failure clusters + exemplar 链接 + 具体 trace 摘要。在 `promotions_to_design:`列出"已经 promote 到 design 的 failure_modes 条目"。

## 产出清单

| 文件 | 内容 |
|---|---|
| `eval-design.md` | front-matter 里 `agent_triage:` 命名空间 + body 的推导叙事 |
| `runs/agent-triage/<ts>/report.md` | 本次跑的快照，含 cluster preview + exemplars |
| `runs/agent-triage/<ts>/failure-clusters.json` | 原始聚类数据（机器产物） |
| `runs/agent-triage/<ts>/verdicts.jsonl` | 每条 trace 的分类结果（机器产物） |

**没有** `dist/` 产物 —— triage 是 "归纳发现" 阶段，不出最终交付物。用户装 distill + calibrate + judge-bundle 之后才有 `dist/judge-bundle/`。

## 关键反模式（agent 轨迹特有）

- **只抽第一条 user 消息**。多轮信息全漏。必须抽所有 user 消息。
- **用未压缩的 raw trace 喂 judge**。几 MB 每条，成本爆炸且 judge 效果也差。先压到 ≤ 30 KB per trace。
- **把 failure mode 当成可上线的 principle**。它是"归纳发现"，需要后续 skill（bootstrap 消化为 v0 principle；攒人工标签后 distill 精化；calibrate 校准 TPR/TNR）才能升级为正式 principle。在 eval-design.md 里就体现为 `agent_triage.failure_modes` vs `principles` 两个不同的字段。
- **把 failure_modes 直接当 labels 传给 distill**。distill 要的是 per-sample 的 `{input, output, label}`；failure_modes 是分类。先走 bootstrap 攒标签。
- **聚类数量超过 7 类**。人类记不住，真正重要的就是前 5 类。
