---
name: Meta Eval 设计调研
overview: 基于36个开源项目（含evals-skills）的深度分析，提取eval/judge/grader框架的共性模式，为agent harness中的meta eval提供设计启发和方案建议。
todos:
  - id: confirm-scope
    content: 确认调研范围和分析结果是否满足需求
    status: completed
  - id: design-architecture
    content: 设计 meta eval 架构（SKILL.md + domains/ + config）
    status: completed
  - id: v1-review
    content: V1 批判性审阅 + 修改
    status: completed
  - id: e2e-validation
    content: 在 OpenClaw 场景做实验 1 端到端验证
    status: pending
  - id: public-dataset-experiment
    content: 公开数据集复现实验（对开源社区）
    status: pending
isProject: false
---

# Meta Eval 设计启发：开源评估框架共性模式调研报告

## 零、设计约束（用户确认）

- **目标用户**：数据标注高度自动化 / 业务场景评测冷启动 / 广泛的评测与优化工作
- **交互形态**：Claude Code / Codex CLI skill，对话式完成 eval method / eval set / eval grader 全流程
- **配置文件**：必要且最小原则，仅用于可复现性
- **执行引擎**：不依赖（栈无关，避免过重环境依赖）
- **核心输出**：Skill 指令 + 轻量配置文件，而非代码库或 SDK
- **领域库**：社区驱动的评测知识库，提供场景最佳实践，鼓励贡献

## 一、调研范围

共调研 36 个开源项目，覆盖 5 大类别：端到端评估框架（12 个）、专用 Judge 模型（5 个）、Meta-Evaluation 框架（9 个）、Agent 评估基准（5 个）、资源汇总（5 个），以及本地项目 evals-skills。

---

## 二、核心发现：六大共性设计模式

### 模式 1：统一的最小评估单元

所有框架都收敛到一个共同的核心抽象：

```
Input + Output (+ 可选 Expected/Context/ToolTrace)
    → Grader/Scorer/Metric
    → Score + Explanation
```

- OpenJudge: `Grader(sample) -> GradeResult`
- DeepEval: `LLMTestCase -> Metric.measure() -> score`
- Promptfoo: `Test -> Assertion -> pass/fail`
- Braintrust: `Evaluator(output, expected, input) -> Score`
- evals-skills: 不定义运行时类型，但 `write-judge-prompt` 中定义了等价的四组件模板

**启发**：Meta eval 的输出应能映射到任意框架的评估单元。

### 模式 2：声明式配置 + 命令式逃生舱

- Promptfoo/lm-eval: YAML 声明式
- DeepEval: Python 代码式 (pytest)
- evals-skills: Markdown Skill（自然语言声明式）
- OpenJudge: 混合（Python + Playground UI）

**启发**：Meta eval 应先生成声明式配置草案（低熵），复杂逻辑提供代码扩展点。

### 模式 3：评分器的三层谱系

```
Level 1: 代码/规则评分器（确定性最高，成本最低）
  - 字符串匹配、正则、JSON schema、单元测试
  
Level 2: LLM-as-Judge（灵活性高，需校准）
  - Binary pass/fail + CoT reasoning
  - Rubric-based scoring
  - Pairwise comparison

Level 3: 训练式 Judge 模型（精度高，成本高）
  - Prometheus, JudgeLM, CompassJudger
```

所有高质量系统都遵循**确定性优先原则**：能用 Level 1 的不用 Level 2，能用 Level 2 的不用 Level 3。evals-skills 通过 `error-analysis` 的决策树显式编码了这个分流逻辑。

### 模式 4：校准与验证是必需品

- evals-skills `validate-evaluator`: TPR/TNR + Rogan-Gladen 偏差修正 + Bootstrap CI
- LLM-Rubric: 小网络拟合 LLM 分布到人标
- RubricEval RAF: 多裁判粗筛 -> 细粒度重评 -> 元裁判仲裁
- FBI: 构造性扰动检验评估器盲点
- RewardBench: 标准化的奖励模型验证基准

**启发**：Meta eval 必须内置校准模块。不经校准的 LLM judge 不应上线。

### 模式 5：人机协作的明确边界

跨项目的共识边界：

**可自动化的步骤**:
- eval audit 诊断检查（检查 artifact 存在性、格式）
- 合成数据的 tuple 扩展与查询生成
- TPR/TNR 计算和 bootstrap CI
- 标注界面代码生成
- Recall@k 计算和 chunking grid search
- 偏差修正计算

**必须人工参与的步骤**:
- Error analysis 前 30-50 条 trace 审阅（认知锚点）
- Failure category 的命名与定义（领域知识）
- Pass/fail 标准的精确定义（业务判断）
- Borderline case 的 few-shot example 选择
- "是否值得建 evaluator" 的业务决策
- 合成数据维度定义的现实性确认

### 模式 6：低熵控制机制

跨框架的确定性保障手段：
- **Binary 而非 Likert**：evals-skills、Promptfoo 的 assert
- **One-failure-mode-per-judge**：evals-skills 的核心约束
- **Structured output + JSON schema**：OpenJudge、DeepEval、Braintrust
- **Template-driven**：所有框架都提供模板而非自由发挥
- **Anti-pattern 清单**：evals-skills 的"via negativa"设计
- **固定 model version + temperature**：Bloom seed.yaml、Meta-Harness
- **数值阈值**：~100 traces、TPR/TNR > 90%、50+50 标签

---

## 三、evals-skills 的独特贡献

evals-skills 的核心创新在于它是**唯一一个解决"评什么才对"问题的项目**，而其他框架主要解决"用什么跑、分数怎么算"。

### Skill DAG 工作流拓扑

```
eval-audit (入口/路由器)
    ├── error-analysis ← build-review-interface
    │       │
    │       ├── generate-synthetic-data (如果 traces < 100)
    │       │
    │       └── write-judge-prompt (每个 failure mode 一个)
    │               │
    │               └── validate-evaluator (TPR/TNR 校准)
    │
    └── evaluate-rag (RAG 专用分支)
```

### 核心设计哲学

1. **"评估是认知过程，不是计算过程"** — 不能跳过理解系统如何失败
2. **"Agent 是认知加速器，不是认知替代器"** — Skill 引导人机协作
3. **"低熵约束产生高质量输出"** — Binary、模板化、反模式清单

### 与其他框架的互补关系

| 维度 | 其他框架 | evals-skills |
|------|---------|-------------|
| 解决的问题 | 用什么跑、分数怎么算 | 评什么才对、怎么校准 |
| 抽象单位 | 代码类/API | 过程性 Skill 指令 |
| 与技术栈关系 | 深度耦合 | 栈无关，可配合任意框架 |
| 最大优势 | 即开即用 | 领域适配精度高 |

---

## 四、Meta Eval 设计

> **注意**：本节为初始设计稿的历史记录。实际实现已根据 V1 审阅反馈做了大量修改。请以项目根目录的实际文件为准：[SKILL.md](../SKILL.md)、[domains/](../domains/)

### 架构

```
meta-eval-skills/
  ├── SKILL.md              # 核心技能（唯一入口，~260 行）
  ├── domains/              # 领域食谱（参考数据，含 borderline cases + calibration pitfalls）
  │   ├── code-generation.yaml
  │   ├── data-annotation.yaml
  │   ├── rag-pipeline.yaml
  │   └── agent-trajectory.yaml
  ├── scripts/review.sh     # 批判性审阅脚本
  └── (产出到用户工作区)
      ├── meta-eval.yaml    # 持久化配置（增量更新）
      └── graders/           # 生成的 grader 脚本和 judge prompt
```

没有 registry、没有 search engine、没有 SDK。Claude Code 直接读文件。

### V1 审阅后的关键设计变更

| 变更 | 原设计 | 修改后 | 原因 |
|------|--------|--------|------|
| 蒸馏路径 | 6 行简述 | 7 步详细流程（含抽样、分组对比、残差检查） | 唯一差异化能力需要充分深度 |
| 执行层 | "Any language, keep it simple" | 明确 `graders/` 目录、文件命名、校准脚本模板 | agent 需要具体的操作指引 |
| 状态持久化 | 仅 Step 6 最终输出 | 每步增量更新 meta-eval.yaml | 防止多轮对话 context 丢失 |
| 冷启动路径 | Step 2 → Step 5 断裂 | Step 5 加入冷启动数据获取指导 | 砍掉 generate-synthetic-data 后需要替代方案 |
| 领域食谱 | criteria + anti-patterns | 增加 borderline_cases + calibration_pitfalls + typical_baselines | 从 checklist 升级为经验手册 |
| 受众定位 | 广泛的评测工作 | 核心聚焦标注蒸馏，冷启动为次要 | 差异化价值集中在蒸馏路径 |

### 设计决策说明

| 决策 | 理由 |
|------|------|
| 一个 SKILL.md 而非 5 个分阶段 skill | Claude Code 对单一、聚焦的指令响应最好。多 skill 编排增加认知负荷 |
| 领域食谱是平铺 YAML 而非嵌套目录 | 一个文件 = 一个 domain。Claude 一次 read 就能获取全部上下文 |
| 不搞检索机制，靠 Claude 自行匹配 | Glob domains/*.yaml + 读 applies_when 字段即可。额外的检索层是过度设计 |
| 配置不含 hash/version/timestamp | 用户通过 git 管理版本。配置只存 eval 逻辑本身 |
| 不内置批量执行逻辑 | 栈无关。批量执行由用户的环境决定（脚本/notebook/CI） |
| 校准步骤复用 evals-skills 的方法 | TPR/TNR + Rogan-Gladen 是经过验证的方法，无需另起炉灶 |

---

## 六、场景适配度评估

| 场景 | 适配度 | 评估 |
|------|--------|------|
| **冷启动评测** | 强 | 最自然的切入点。用户不知道从哪开始，domain recipe 价值最大 |
| **标注数据蒸馏** | 强 | 最差异化场景。没有其他工具做"从标注偏好蒸馏可复用 principles" |
| **RAG 评测** | 中 | evals-skills 已有 evaluate-rag，meta-eval 增量价值有限 |
| **Agent 轨迹评测** | 中偏强 | 确实欠缺好工具，但复杂度可能超出单一 SKILL.md 引导范围 |
| **内容审核** | 中 | Giskard/Bloom 已覆盖较好，增量不大 |
| **模型微调评测** | 弱 | Pairwise 是具体评分模式，不太需要 meta 层引导 |

**结论**：实验验证聚焦冷启动 + 标注蒸馏。其余场景留作通用性论证。

---

## 七、领域库种子（精简后）

初始只做 4 个高质量 domain，不铺面：

| Domain | 来源 | 理由 |
|--------|------|------|
| **code-generation** | SWE-bench, OpenJudge code graders | 标准明确，criteria 容易定义 |
| **data-annotation** | OpenClaw 场景 + evals-skills | 核心验证场景，市场确实缺 |
| **rag-pipeline** | RAGAS, evals-skills evaluate-rag, DeepEval | 成熟领域，patterns 丰富 |
| **agent-trajectory** | AgentBench, OpenHands, Anthropic practices | 欠缺好工具，有独特价值 |

不做的：
- ~~text-quality~~：太泛，"文本质量"不是 domain 是维度，应拆到具体场景
- ~~safety-moderation~~：专业领域受众窄，后续社区贡献
- ~~reward-modeling~~：太专业，初期受众极小

---

## 八、验证实验计划

### 实验 1（主实验）：OpenClaw 标注蒸馏

从 OpenClaw tasks 的已有标注数据蒸馏 meta principles，产出 skills 供 Claude Code 使用，获得 task-specific grader/eval set 实现 data scale up。

**关键对比**：

| 组别 | 方法 | 指标 |
|------|------|------|
| 对照 A | Zero-shot LLM 标注（无指导） | 与 held-out 人标的 TPR/TNR |
| 对照 B | Few-shot LLM 标注（直接用 N 条标注样本，N = 实验组看到的蒸馏源数量） | 同上 |
| 对照 C | 有经验的工程师手写 judge prompt（30 分钟限时） | 同上 |
| 实验组 | Meta-eval 蒸馏 principles → judge → 标注 | 同上 |

**指标要求**（V1 审阅后补充）：
- TPR/TNR（主指标）
- Cohen's Kappa（考虑随机一致性）
- 分层分析：简单/困难/边界 case 分别的表现
- 失败模式分类：哪类错误 meta-eval 修复了/引入了

**公平性控制**：对照 B 和实验组看到相同数量的标注数据，区别仅在于是否经过结构化蒸馏。

直接回答："结构化 principle 蒸馏比朴素 few-shot 好多少？比人工手写好多少？"

### 实验 2（对开源社区）：公开数据集复现

在 Hugging Face 公开标注数据集上复现全流程：取 50 条标注 → 蒸馏 principles → 构建 judge → 校准 → 报告 TPR/TNR。**完全可复现**，社区可 fork 验证。

建议预注册实验设计：在跑实验前将指标、阈值、停止条件 commit 到 repo。

### 实验 3（对学术界）：定制化 vs 通用 Judge 方法论对比

**V1 审阅修正**：原设计用 Claude Sonnet vs Prometheus-2 7B 是模型规模碾压，不是方法论胜利。修正后控制变量：

| 组别 | 方法 | 控制变量 |
|------|------|---------|
| 对照 A | Prometheus-2 7B 通用 judge 直接打分 | 通用 prompt + 专用小模型 |
| 对照 B | 通用 judge prompt + Claude Haiku（参数量接近 7B 级） | 通用 prompt + 通用小模型 |
| 实验组 A | Meta-eval 定制 prompt + Claude Haiku | 定制 prompt + 通用小模型 |
| 实验组 B | Meta-eval 定制 prompt + Claude Sonnet | 定制 prompt + 通用大模型 |

这样可以分离两个效应：(1) 定制化 prompt 的增量价值（对比 B vs 实验 A），(2) 模型规模的增量价值（对比实验 A vs 实验 B）。

### 实验 4（对工程社区）：冷启动速度

5 个不同 LLM 应用场景，对比有/无 meta-eval 引导下构建 eval 的时间和最终 TPR/TNR。

### 优先级

| 顺序 | 实验 | 难度 | 说服对象 |
|------|------|------|---------|
| 1 | OpenClaw 蒸馏 | 中 | 内部团队 |
| 2 | 公开数据集复现 | 低 | 开源社区 |
| 3 | 定制化 vs 通用 Judge | 中 | 学术界 |
| 4 | 冷启动速度 | 低 | 工程社区 |

---

## 九、V1 审阅后的修改记录

基于 Claude Opus 批判性审阅（2026-04-15），完成以下修改：

### P0 修改
- SKILL.md: "From annotations" 蒸馏路径从 6 行扩展到 7 步详细流程
- SKILL.md: 明确了 `graders/` 目录、文件命名、校准脚本模板、graders schema

### P1 修改
- SKILL.md: 新增 "Incremental Persistence" 节和 "When to Re-run" 节
- SKILL.md: Step 5 新增冷启动数据获取指导
- SKILL.md: Step 2 新增 "Mixed starting point" 路径
- 领域食谱: 每个增加 borderline_cases、calibration_pitfalls、typical_baselines

### P2 修改
- README: 收窄定位，核心场景为标注蒸馏
- 实验 1: 增加对照 C（人工手写）和更丰富的指标
- 实验 3: 修正为控制变量设计，分离 prompt 定制化和模型规模两个效应

详见 docs/review-v1.md

---

## 十、下一步

1. 在 OpenClaw 场景上做实验 1 的端到端验证
2. 公开数据集复现实验
3. 根据实验结果迭代 SKILL.md 和领域食谱
4. 开放社区贡献
