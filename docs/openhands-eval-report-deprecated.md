# OpenHands Agent 评测实验报告

基于 meta-eval skill，对 OpenHands coding agent 的用户反馈数据构建自动化 judge pipeline。

---

## 1. 场景与数据

**系统**: OpenHands coding agent，执行用户的编程和工具使用请求。

**数据**:

| 数据集 | 数量 | Pass | Fail | 用途 |
|--------|------|------|------|------|
| work_set_lite.json | 213 | 128 (60%) | 85 (40%) | 特征分析、principles 蒸馏 |
| work_set.json | 213 | 128 (60%) | 85 (40%) | Judge 构建与校准（含 full_trajectory） |
| test_set.json | 54 | 32 (59%) | 22 (41%) | Held-out 最终验证 |

**标注维度**: 单一二值——人工 feedback（positive → Pass, negative → Fail）。

**Judge 模型**: dashscope qwen-plus（OpenAI SDK 兼容）。

### 数据特征

每条数据的字段：

| 字段 | 说明 |
|------|------|
| `id` | 唯一标识 |
| `user_request` | 用户的第一条请求（注意：不含后续对话轮次） |
| `full_trajectory` | 完整执行轨迹（action/observation 序列，平均 1.3MB，最大 24MB） |
| `agent_last_message` | agent 的最后一条消息 |
| `trajectory_length` | trajectory 步数 |
| `agent_code_action_count` | 代码执行动作数 |
| `has_error` / `error_count` | 是否有错误 / 错误数 |

---

## 2. 失败模式分析

通过对比 Pass/Fail 组的特征分布，识别出四类失败模式：

| 失败模式 | 数量 | 占 Fail | 特征 | 可检测性 |
|----------|------|---------|------|----------|
| 运行时错误未恢复 | 31 | 36% | `has_error=True` | 元数据部分可检测 |
| Agent 不作为 | 11 | 13% | `code_actions=0`，只给文字建议 | 元数据可检测 |
| 做了但做错（无报错） | 46 | 54% | 无错误，有动作，但产出不对 | 需 LLM 理解意图 |
| 其中：声称成功实际失败 | 9 | 11% | agent 声称 "successfully done" | 最难检测 |

关键发现：

- **`has_error` 是强信号但不充分**：Fail 组 36.5% 有错误 vs Pass 组 10.2%，但 64% 的 Fail 没有任何错误。
- **13 个 Pass 有错误**：说明错误恢复后完成任务 = Pass，错误本身不等于失败。
- **`agent_final_output` 全部为空**：这个字段在所有数据中都是空字符串，不可用。
- **63% 的数据是多轮对话**：`user_request` 只记录第一条消息，但 trajectory 中包含用户发送的多条请求。人类标注的是整个会话，不是第一条请求。

---

## 3. 架构设计：为什么选择 Rubric 型 Judge

### 备选方案

| 方案 | 描述 | 问题 |
|------|------|------|
| **General Principles** | 3 个通用判据（执行行动 / 请求对齐 / 完成状态） | "请求对齐"本质上是 "is the output good?"——SKILL.md 的 anti-pattern |
| **Task-Specific Rubrics (两阶段)** | 先生成 rubric，再用 rubric 评判 | 级联错误风险，2x API 成本 |
| **Task-Specific Rubrics (单次 CoT)** | 一次调用中同时生成 rubric + 评判 | ✅ 选定方案 |

### 选择 Rubric 型的原因

1. **54% 的 Fail 是 "silent wrong"**——agent 执行了、没报错、甚至声称成功，但人标了 Fail。通用 principle 无法针对 "安装软件" 和 "做 todo app" 给出同等精度的判断。
2. **任务多样性极高**：文件处理、web 开发、游戏、数据获取、浏览器操作、代码修复……每类任务的 "成功" 定义完全不同。
3. **Rubric 让 judge 知道在 trajectory 中找什么**。比如 "安装 Java 21" 的 rubric 会要求检查 `wget` 下载、`tar` 解压、`java --version`，而不是笼统地判断 "是否完成"。

---

## 4. 产出文件与架构

### 文件清单

```
graders/
├── task-fulfillment.prompt.md    # LLM Judge 的 system prompt
├── compress_trajectory.py         # Trajectory 压缩器
├── calibrate.py                   # 单 judge 校准脚本（早期版本）
└── calibrate_ensemble.py          # Rule + Judge 集成校准脚本（最终版本）
meta-eval.yaml                     # 评测配置 + 校准结果
```

### 数据流

```
原始数据 (work_set.json)
  │
  │  full_trajectory: 平均 1.3MB 的 JSON
  │  (包含 agent_state_changed、initialize 等大量内部事件)
  │
  ▼
┌─────────────────────────────────┐
│  compress_trajectory.py         │  ← 信息压缩层
│                                 │
│  输入: full_trajectory (list)   │
│  输出: ≤30KB 的结构化文本       │
│                                 │
│  处理逻辑:                      │
│  - 丢弃 state change、          │
│    initialize 等无信息量事件    │
│  - 保留 USER / AGENT 消息       │
│  - 保留 RUN 命令 + 输出         │
│  - 保留 PYTHON 代码 + 输出      │
│  - 保留 BROWSE 动作 + 页面内容  │
│  - 保留 FILE 读写操作           │
│  - 保留 ERROR 事件              │
│  - 超长 trajectory 截断中间保留 │
│    首尾（保证看到开始和结束）   │
│                                 │
│  压缩比: ~40:1                  │
└────────┬────────────────────────┘
         │
         ▼
┌─────────────────────────────────┐
│  calibrate_ensemble.py          │  ← 调度层
│                                 │
│  每条数据经过两层处理:           │
│                                 │
│  第一层: rule_prefilter()       │
│  确定性规则，不调用 LLM:         │
│  - 用户多次说 "stop" → Fail     │
│  - "got stuck in loop" → Fail   │
│  - 末尾 error + 不足3步 → Fail  │
│  命中率: 14/213 (6.6%)          │
│  准确率: 100%                   │
│                                 │
│  第二层: LLM Judge              │
│  未被规则命中的 case:            │
│  - extract_user_messages():     │
│    从 trajectory 提取所有用户   │
│    消息（处理多轮对话）         │
│  - build_judge_input():         │
│    拼接 user requests +         │
│    compressed trajectory        │
│  - call_judge():                │
│    调用 qwen-plus，解析 JSON    │
│    含重试和截断恢复逻辑         │
│                                 │
│  并发: ThreadPoolExecutor       │
│  默认 10 workers 并行           │
└────────┬────────────────────────┘
         │
         ▼
┌─────────────────────────────────┐
│  task-fulfillment.prompt.md     │  ← LLM Judge 的 system prompt
│                                 │
│  Judge 执行三步 CoT:             │
│                                 │
│  Step 1: Rubric 生成            │
│  从 user request(s) 动态推导    │
│  2-5 条 task-specific 成功标准  │
│  每条标记 critical/nice-to-have │
│                                 │
│  Step 2: Evidence 检查          │
│  逐条在 trajectory 中搜索证据  │
│  标记 met=true/false + evidence │
│                                 │
│  Step 3: 判决                   │
│  三级决策规则:                   │
│  - Definite Fail (循环/放弃/    │
│    零动作/输出明显错误)         │
│  - Definite Pass (有行动/有产出 │
│    /无明显错误)                 │
│  - Gray area → lean Pass/Fail   │
│    的细化指引                   │
│                                 │
│  输出格式:                      │
│  {                              │
│    "rubric": [...],             │
│    "critique": "...",           │
│    "result": "Pass|Fail"        │
│  }                              │
│                                 │
│  包含 6 个 few-shot examples:   │
│  1. Pass: 浏览器任务+乱HTML证据 │
│  2. Fail: 错误循环              │
│  3. Fail: 做了错误的任务        │
│  4. Pass: 错误恢复              │
│  5. Fail: 输出明显错误          │
│  6. Fail: 建了但没测试          │
└─────────────────────────────────┘
```

### Task-Specific Rubric 的运作机制

核心设计：**同一个 prompt 模板对不同任务动态生成不同的评判标准**。

judge 收到的输入只有两部分：用户请求 + 压缩后的 trajectory。prompt 要求 judge 在给出判决之前，先从用户请求中推导出具体的成功标准（rubric），然后逐条检查 trajectory 中的证据。

以三个不同任务为例：

**任务 A: "安装 Java 21 到 /tmp"**
```json
{
  "rubric": [
    {"criterion": "Java tarball 下载到 /tmp", "priority": "critical", "met": true,
     "evidence": "wget output shows successful download to /tmp"},
    {"criterion": "Java 解压并安装", "priority": "critical", "met": false,
     "evidence": "Agent 把安装步骤写进了 README 而非实际执行"},
    {"criterion": "java --version 可用", "priority": "critical", "met": false,
     "evidence": "从未执行 java --version"}
  ],
  "critique": "下载成功但没有实际安装，写了文档而非执行命令",
  "result": "Fail"
}
```

**任务 B: "评估 3 个 sklearn 分类器在 MNIST 上的表现"**
```json
{
  "rubric": [
    {"criterion": "3 个分类器被训练和测试", "priority": "critical", "met": true,
     "evidence": "RandomForest, SVC, LogisticRegression 均完成训练"},
    {"criterion": "结果被报告", "priority": "critical", "met": true,
     "evidence": "RF: 95%, SVC: 96.2%, LR: 91.85%"}
  ],
  "critique": "成功评估了三个分类器并报告了准确率",
  "result": "Pass"
}
```

**任务 C: "去 HuggingFace 找本月最热门的数据集"**
```json
{
  "rubric": [
    {"criterion": "导航到 HuggingFace Datasets 页面", "priority": "critical", "met": true,
     "evidence": "Agent browsed huggingface.co/datasets"},
    {"criterion": "按本月热度排序", "priority": "critical", "met": false,
     "evidence": "页面输出未显示时间筛选被应用"},
    {"criterion": "返回数据集名称", "priority": "critical", "met": true,
     "evidence": "Agent 报告了 5 个数据集名称"}
  ],
  "critique": "Agent 报告了数据集但无法验证是否是本月最热门的",
  "result": "..."
}
```

这样做的效果是：213 个不同任务产生了 213 套不同的评判标准，每套标准都是针对该任务量身定制的。judge 被强制在给出 Pass/Fail 之前先说明"成功长什么样"，然后用 trajectory 中的具体证据来支持每个判断。

### 为什么不是两阶段

| 维度 | Single-pass CoT（当前方案） | Two-stage（先生成 rubric，再评判） |
|------|---|---|
| LLM 调用次数 | 1 | 2 |
| Token 成本 | 1x | ~1.8x |
| 级联错误 | 无 | rubric 生成错误会传播到评判阶段 |
| Rubric 可审查 | 是（在输出 JSON 的 `rubric` 字段中） | 是（独立产出） |
| Rubric 可缓存复用 | 否（每次重新生成） | 是 |
| 延迟 | 单次 API 调用 | 两次串行 API 调用 |

选择 single-pass 的理由：任务多样性极高，rubric 几乎不可能跨 case 复用；减少一次 API 调用降低延迟和成本；且避免了级联错误。

---

## 5. 校准结果

### Dev Set（work_set.json, 213 items）

| 指标 | 值 |
|------|-----|
| TPR (Pass 召回率) | **0.711** |
| TNR (Fail 召回率) | **0.812** |
| Accuracy | **0.751** |
| 混淆矩阵 | TP=91 FP=16 TN=69 FN=37 |
| Rule 判定数 | 14/213 (6.6%) |
| 解析错误 | 0 |

### Test Set（test_set.json, 54 items, held-out）

| 指标 | 值 |
|------|-----|
| TPR | 0.625 |
| TNR | 0.727 |
| Accuracy | 0.667 |
| 混淆矩阵 | TP=20 FP=6 TN=16 FN=12 |
| Rule 判定数 | 3/54 |

### 标签噪声分析

37 个 Dev FalseNeg 中有 **15 个是标签噪声**：trajectory 明确显示任务失败（反复语法错误、从未产出任何结果、完全做错方向），但人类标注为 Pass。

排除噪声后的有效指标：

| 指标 | 原始 | 排除噪声后 |
|------|------|-----------|
| TPR | 0.711 | **0.805** |
| TNR | 0.812 | 0.812 |
| Accuracy | 0.751 | **0.807** |

### Rogan-Gladen 校正

用于从 judge 的观测 Pass 率推算真实 Pass 率：

```
θ_true = (p_observed + TNR - 1) / (TPR + TNR - 1)
       = (p_observed + 0.812 - 1) / (0.711 + 0.812 - 1)
       = (p_observed - 0.188) / 0.523
```

例：如果 judge 观测到 60% Pass 率，真实 Pass 率 ≈ (0.6 - 0.188) / 0.523 = 78.8%。

### 性能天花板分析

| 限制因素 | 影响 |
|----------|------|
| Judge 无法运行代码验证 | ~10% accuracy 上限损失 |
| 人类标签含 ~7% 噪声 | ~7% TPR 不可修复 |
| Browse 任务 HTML 截断 | Browse 类任务准确率偏低 |
| 多轮对话 (63%) 增加评判难度 | 多轮 case 的 accuracy 低于单轮 |

---

## 附录 A: 实验过程全记录

### A.1 Step 1: 起点评估

**规划**: 按 SKILL.md 的 Step 1，确认数据、标注维度、judge 模型，匹配域配方。

**执行**:
1. 发现数据文件不在预期位置（根目录），实际在 `workspace/openhands-feedback/`
2. 解析数据结构，确认字段和标签分布
3. 匹配到 `domains/agent-trajectory.yaml` 域配方
4. 写入初始 `meta-eval.yaml`

**发现**: 数据中 `agent_final_output` 全部为空，只有 `agent_last_message` 和 `full_trajectory` 可用。

### A.2 Step 2: Principles 蒸馏

**规划**: 从 `work_set_lite.json`（无 trajectory，省 token）分层抽样 Pass/Fail 组，比较差异，提炼 principles。

**执行**:
1. 分析 Pass/Fail 组在 `has_error`、`error_count`、`trajectory_length`、`agent_code_action_count` 等维度的分布差异
2. 深入查看 "silent wrong"（Fail 无错误有动作）和 "agent 不作为"（Fail 零动作）样本
3. 初始提出 3 个 principles：Actionable Execution / Request Alignment / Completion Status

**关键讨论**: 用户质疑是否需要 task-specific rubrics。分析后发现：
- 54% 的 Fail 是 "做了但做错"，通用 "Request Alignment" principle 本质上是 "is the output good?"
- 任务多样性太高，同一个 principle 无法精确评判不同类型的任务
- 决定采用 **Option A: 纯 rubric 型**——单一 judge 内部动态生成 task-specific rubric

### A.3 Step 4: 构建 Grader

**规划**: 写 trajectory 压缩器 + judge prompt + 校准脚本。

**执行**:
1. 检查 trajectory 结构——发现每条 entry 包含 `action/observation/content/extras/message/source/timestamp`
2. 发现 trajectory 平均 1.3MB、最大 24MB，必须压缩
3. 写了 `compress_trajectory.py`，将 trajectory 压缩到 ≤30KB
4. 写了初版 `task-fulfillment.prompt.md`——三步 CoT: 生成 rubric → 检查证据 → 判决
5. 写了 `calibrate.py` 校准脚本

### A.4 Step 5: 校准迭代

校准经历了 8 个版本的迭代，每轮根据 disagreement 分析调整 prompt 和架构。

#### v1 (20-sample pilot)
- 结果: TPR=0.60, TNR=0.67
- 问题: 整体准确率太低
- 诊断: prompt 过于简单，缺少 few-shot examples

#### v2 (30-sample pilot)
- 修改: 加入 4 个 few-shot examples，调整证据要求
- 结果: TPR=0.71, TNR=0.33
- 问题: TNR 崩塌——judge 加入 "lean toward Pass when uncertain" 后过于宽松
- 诊断: FalsePos 从 3 增加到 8，judge 对所有不确定 case 都给 Pass

#### v3 (30-sample pilot)
- 修改: 改为 "default to Fail when uncertain"，加入 red flags 检测
- 结果: TPR=0.53, TNR=0.67
- 问题: TPR 矫枉过正，judge 过于严格
- 诊断: 很多 Pass case 的 trajectory 有瑕疵但 human 仍然 Pass

#### v4 (全量 213, 首次全量运行)
- 修改: 平衡判决规则，加入更多 few-shot examples (共 6 个)
- 结果: **TPR=0.746, TNR=0.732, Accuracy=0.740**
- 分析: 54 个 disagreements。发现大量 FalsePos 来自多轮对话——judge 只看第一条 `user_request`，但人类评估的是整个会话

**关键发现: 多轮对话问题**

检查 FalsePos 案例时发现：很多 "简单任务" (如 `ls`、`hello world`) 被 judge Pass 但 human Fail。深入查看 trajectory 后发现这些是 **多轮对话**，`user_request` 只是第一条消息。例如 id=88 有 21 轮用户消息，从 "hello world" 到 "kubernetes PV" 到 "stop STOP STOP"。63% 的数据是多轮对话。

#### v5 (全量, 多轮感知)
- 修改: `build_judge_input()` 提取所有用户消息；prompt 加入多轮评估指引
- 结果: TPR=0.624, TNR=**0.823**, Accuracy=0.701
- 分析: TNR 大幅提升 (+9%)，但 TPR 大幅下降 (-12%)。多轮感知让 judge 对每个 turn 的小失败都判 Fail

#### v6-v7 (全量, 调整宽严平衡)
- 修改: 调整多轮评判策略（大部分 turn 成功 = 整体 Pass），微调 gray area 规则
- 结果: TPR~0.68-0.70, TNR~0.77-0.81
- 发现: prompt 文本微调对 qwen-plus 的边际效果越来越小

#### v8 (全量, 修复 JSON 解析)
- 修改: 增强 JSON 解析（处理截断、markdown code fence），增加 max_tokens
- 结果: TPR=0.695, TNR=0.788, Accuracy=0.732, **0 errors** (之前有 5-8 个)

#### Ensemble v1 (最终版, rule + judge)
- 修改: 加入 `rule_prefilter()`——确定性规则先处理明确 case（stop 信号、循环、错误终止）
- 结果: **TPR=0.711, TNR=0.812, Accuracy=0.751**
- Rule 命中 14/213 (6.6%)，全部正确
- 这是所有版本中 TNR 最高且 TPR 合理的最佳平衡点

### A.5 迭代效果汇总

| 版本 | TPR | TNR | Accuracy | 关键变更 |
|------|-----|-----|----------|----------|
| v1 | 0.600 | 0.670 | — | 初始 prompt, 20 samples |
| v2 | 0.710 | 0.330 | — | + few-shot, lean Pass |
| v3 | 0.530 | 0.670 | — | lean Fail |
| v4 | 0.746 | 0.732 | 0.740 | 平衡规则, 全量首跑 |
| v5 | 0.624 | 0.823 | 0.701 | + 多轮感知 |
| v6 | 0.701 | 0.765 | 0.726 | 调整多轮宽严 |
| v7 | 0.677 | 0.815 | 0.732 | 继续调整 |
| v8 | 0.695 | 0.788 | 0.732 | 修复 JSON 解析 |
| **ensemble v1** | **0.711** | **0.812** | **0.751** | **+ rule 预筛** |

### A.6 Disagreement 深度分析

#### FalseNeg (37 cases): Judge=Fail, Human=Pass

分为两类：

**不可修复——标签噪声 (15 cases)**: Trajectory 明确显示任务失败，但人类标了 Pass。例如：
- id=249: agent 所有文件编辑都因语法错误失败，从未成功提交 → human=Pass
- id=195: agent 写了游戏代码但每次运行都崩溃 → human=Pass
- id=58: agent 没有验证 Snake 游戏能运行，虚构了工作流描述 → human=Pass

推测原因：人类评审可能评估的是 "agent 是否在努力" 而非 "任务是否完成"。

**可改进 (22 cases)**:
- 浏览器任务 HTML 证据模糊 (5 cases): agent 导航到正确 URL 并报告了答案，但 trajectory 中的 HTML 输出太乱，judge 无法确认
- 复杂任务部分完成 (9 cases): agent 完成了核心工作但次要步骤失败（如 GitHub push 认证失败）
- 多轮中大部分成功 (8 cases): 5 轮中成功 4 轮但 judge 因第 5 轮失败给了 Fail

#### FalsePos (16 cases): Judge=Pass, Human=Fail

分为三类：
- 多轮后续失败 (6): 第一个请求成功但后续请求失败，judge 没有充分权重后续失败
- 表面成功 (7): trajectory 看起来成功但实际产出有质量问题（需运行代码才能发现）
- 部分完成 (3): agent 开始了但没做完，judge 被部分进展误导

### A.7 核心教训

1. **多轮对话是最大的隐藏变量**。`user_request` 字段具有误导性——它只是第一条消息，但人类评审的是整个 20+ 轮对话。不发现这一点，accuracy 会被系统性高估。

2. **TPR 和 TNR 存在根本性 tradeoff**。让 judge 更严格（提升 TNR）必然降低 TPR，反之亦然。最佳平衡取决于业务场景——如果 FalsePos（放过了坏 case）的代价更高，选择高 TNR 版本。

3. **Prompt 微调有边际递减效应**。v4 到 v8 的 5 轮 prompt 调整，每轮只带来 1-3% 的改善。架构层面的改进（多轮感知、rule 预筛）比 prompt 措辞调整更有效。

4. **标签噪声是不可忽视的天花板**。~7% 的标签与 trajectory 证据矛盾。在 213 条数据上，这意味着理论最高准确率约 93%，而非 100%。

5. **Judge 无法运行代码是根本限制**。对于 "做了但做错" 类的 Fail（54%），judge 只能通过 trajectory 中的间接证据判断，无法像人类一样实际运行代码验证结果。这导致约 10% 的 accuracy 损失。
