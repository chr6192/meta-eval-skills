# Meta Eval Skills

[License: MIT](./LICENSE)

给你的 LLM / agent 系统立一套能跑的评测。不是"跑评测的工具"，是 **"设计评测的教练 + 自动化起步脚手架"** —— 你甚至不需要先知道该评什么。

## 快速上手

在 Claude Code 里装 plugin（需要先把仓库作为 marketplace 加入，然后安装）：

```bash
/plugin marketplace add chr6192/meta-eval-skills
/plugin install meta-eval-skills@meta-eval-skills
```

装完后在自己的 eval 项目目录启动 Claude Code / Cursor，直接对话告诉它你手上有什么（agent trace / 两版 prompt / RAG 日志 / 什么都没有）。**从 `meta-eval` 开始**：它是入口路由，根据你说的话，在对话里推荐装对应的子 skill。

## 4 个常见起点

```
"有一堆 agent trace，想看哪些跑挂了"            →  agent-triage
"trace 都带 reward/pass-fail（公开 bench /     →  agent-triage 摸分布 → distill
  harness 自动评测）想蒸馏成 eval 标准"
"改了 prompt，想知道是不是变好了"               →  prompt-regression
"RAG 系统想看答得对不对"                        →  rag-quality
```

每个 skill 的核心不是"跑 judge"，而是**自动从你的数据里推导出"该评什么"**：

- `agent-triage` 读 trace → 聚类失败 → 识别 failure modes
- `prompt-regression` 读两版 prompt 和样本 → 推导 axes of comparison
- `rag-quality` 读 RAG trace → 拆 faithfulness / answer-correctness / retrieval 三层

5-10 分钟自动跑通，**1 次** confirmation，产出 `eval-design.md`（活设计档）+ `runs/<ts>/report.md`（本次快照）+ `graders/`（可导出）。

> **"`prompt-regression` 跟 promptfoo 不就重了吗？"** —— 不重。promptfoo 是"知道要测哪些维度后跑评测"，`prompt-regression` 是"先帮你把维度推出来"，包括你自己没想到的 side effect 和领域标准维度；推完 graders 直接导出去 promptfoo 跑 CI，两者接力。详见 [`docs/why-prompt-regression.md`](./docs/why-prompt-regression.md)。

### Hypothesis-driven vs data-induced：双方法 + 自动决策

`meta-eval` 入口在路由前根据**数据形态 + stakes + 用户偏好**判定 principle 怎么推导，写到 `eval-design.md > derivation_strategy:`：

- **hypothesis-only** —— 凭先验起草 + 规则验证（无数据 / 强先验 / 用户要求避免数据偏见时）
- **data-induced** —— 从数据聚类 / 标签蒸馏 / trace 归纳涌现（数据稠密 + 用户要求避免领域偏见时）
- **hybrid** —— 先 hypothesis 起 baseline，再 data 补遗漏并交叉验证；stakes ≥ production 时**强制 hybrid**

子 skill（`bootstrap` / `distill` / `agent-triage` ...）读这个字段决定走哪条流程。例如 `bootstrap` 在 hybrid 模式下会跑 `scripts/induce_principles.py`（纯 stdlib TF-IDF + 凝聚聚类）涌现 candidates，再与 hypothesis 起草的 5 条交叉对照，标 `hybrid-promoted` / `hypothesis-validated` / `data-induced` 三档可信度供 calibrate 使用。决策矩阵详见 `skills/meta-eval/SKILL.md > §Derivation strategy`。

## 按需深入的 skill

跑完起点 skill 后会建议下一跳。每个 skill 读写同一份 `eval-design.md`，让你按需深入而不一次性吞下整套方法论。

**教练类**（核心；都从输入数据自动推导"该评什么"）：

| Skill            | 触发场景                                              | 输入 / 输出                                                                              |
| ---------------- | ------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `bootstrap`      | 什么都没有？或刚拿到 failure_modes / axes 想消化为 principle    | 起点 → 3-5 条候选 principle + 合成评测集 + 攒标签 roadmap                                       |
| `distill`        | 已有 ≥50 人工标签                                       | 先切 train/dev/test → 从标签蒸馏 principle → 生成 judge                                       |
| `calibrate`      | 想把 judge 从 calibrated:false 升到 true               | TPR/TNR + bootstrap 95% CI；stakes≥production 时跑 Rogan-Gladen；支持 dynamic-rubric judge |
| `redteam`        | jailbreak / 注入 / 过度拒绝                             | **从 policy 推导红线 × 攻击向量** → 攻击集 + ASR + 过度拒绝率按红线配对；stakes=regulated 时强制 sign-off    |
| `dynamic-rubric` | 任务异质性极高                                            | 默认 strict-isolation 两阶段：Phase A 仅看 input 预生成 per-task rubric → Phase B 用统一 grader 读 task_id 对应 rubric + answer 评分。task↔rubric 三重绑定（per-task 文件 / 索引 / verdict 内联）            |

**交付类**（链路尾节点；不做"该评什么"推导，把已设计完的评测打包出去）：

| Skill            | 触发场景         | 输入 / 输出                                                                              |
| ---------------- | ------------- | ------------------------------------------------------------------------------------ |
| `judge-bundle`   | 打包分发给外部     | graders/ + design 快照 + calibration report                                            |


## 核心载体：一份活的 `eval-design.md`

所有 skill 共享同一份 `eval-design.md`（front-matter + markdown），**它就是 meta-eval 方法论的物理化**。

- **Front-matter**（机器可读）：最小共性核心（`scenario` / `stakes` /  `models` / `paths` / `deliverables` / `next_skills_suggested` /  `history`）+ 每个 skill 自己的命名空间（`agent_triage:` /  `prompt_regression:` / `rag_quality:` / `principles:` /  `calibration:` / `redteam:` 等）
- **Body**（人类可读）：推导叙事 —— 为什么评这些、数据从哪来、谁确认过
- **校准状态的唯一权威来源是顶层 `calibration.per_judge[]`**——不要在 `principles[]` 里再嵌一份，避免双来源不同步

**Design vs Report 分层**：

```
<你的工作目录>/
  eval-design.md            长期活着，只装"值得沉淀的发现"（设计元档）
  graders/                  长期资产（prompt / rule 脚本）
  labels/                   人工标注（ground truth，可能含 PII）
  dist/                     最终交付（你最后拿走的东西 / runbook）
  runs/<phase>/<ts>/
    report.md               每次 skill 运行的一次性快照（不污染 design）
```

一次性结果落 `runs/`；值得沉淀的通过 `promotions_to_design:` 桥接回 design。

**并发写入不保护**：本文件假设单会话顺序写入。多会话 / 多人同时跑 skill 可能互相覆盖 —— 在 VCS 层串行化。

Template 在 `[skills/meta-eval/assets/eval-design.md](./skills/meta-eval/assets/eval-design.md)`和 `[skills/meta-eval/assets/eval-report.md](./skills/meta-eval/assets/eval-report.md)`。

## 和 promptfoo / DeepEval / Inspect AI 的区别


| 工具                                                | 定位                | 前提                       |
| ------------------------------------------------- | ----------------- | ------------------------ |
| `promptfoo` / `DeepEval` / `Ragas` / `Inspect AI` | **跑评测**           | 你已经知道评什么、用哪种 assertion   |
| **meta-eval-skills**                              | **设计评测 + 自动化脚手架** | 你不知道从哪下手；skill 自动推导"评什么" |


一句话：**它们是跑评测的工具，本 repo 是设计评测的教练**。设计完可以把 `graders/` 导出到 promptfoo / DeepEval 继续跑，两者不冲突。

## 方法论背书

`[docs/meta-eval-research-report.md](./docs/meta-eval-research-report.md)` —— 对 36 个开源评测 / judge / grader 框架（含 Inspect AI、HELM、RewardBench、Ragas 等）的综述，提取贯穿不同场景的共性（principle / calibration / Rogan-Gladen / pairwise swap-aggregate 等）。本 repo 的方法论骨架（principle 二元化、TPR/TNR 校准、规则 + judge 分层）均源自这份综述。

## Demos: 两条互补路径

`examples/` 下两个独立 demo，形态不同，覆盖 §Hypothesis-driven vs data-induced 决策矩阵的两端。

### A. WildBench × dynamic-rubric（5 min 命令行脚本）

`examples/wildbench/` —— 用 [WildBench](https://huggingface.co/datasets/allenai/WildBench) v2 的 100 条真实 WildChat 用户任务（每题人工标了 6-33 条 checklist）走 dynamic-rubric 完整管道：

```bash
cd examples/wildbench/
export DASHSCOPE_API_KEY=...    # 阿里云百炼 key (https://bailian.console.aliyun.com)
bash run_demo.sh                # zero-install: curl + python stdlib
```

dynamic-rubric judge 在不看 gold checklist 的前提下，对每条 input 自己派生 rubric（Phase A），然后用派生的 rubric 给候选答案打 pass/fail（Phase B），最后用 WildBench 自带 gold checklist 量化校准三个指标：

- **rubric-overall-agreement**: judge 的 pass/fail 与（gold checklist 全过 = pass）的 TPR/TNR
- **rubric-stability**: 同 input 跑 3 次 derive，criterion 内容的语义 Jaccard
- **rubric-sanity**: 派生 rubric vs gold checklist 的语义 IoU

预期输出（省略 ~80 行细节）：

```
[prep_data] wrote 100 items to wildbench_demo.jsonl
[derive_phase_a] n=100 ok=98 schema_fail=2 llm_error=0 -> runs/demo/<ts>/
[score_phase_b] n=98 errors=1 pass_rate=0.71 -> runs/demo/<ts>/verdicts-phase-b.jsonl
[calibrate_three] agreement TPR=0.830 TNR=0.790 stability=0.740 sanity=0.420
[calibrate_three] verdict: calibrated: false (TNR 边缘不达标; 见 calibration_report.md)
report: runs/demo/<ts>/calibration_report.md
```

详细预期输出 + 反模式提醒 + dashscope alias 妥协说明见 [`examples/wildbench/README.md`](./examples/wildbench/README.md)。

### B. OpenHands feedback × distill→calibrate（Claude Code 实跑产物归档）

`examples/openhands-feedback/` **不是命令行一键脚本**，而是 Claude Code 真实跑一次 distill→calibrate 链留下的产物归档（~37 min 对话，549 次 dashscope 调用）：

```bash
# 直接跑 calibrate（数据和 judge prompts 已就绪）
cd examples/openhands-feedback/
export DASHSCOPE_API_KEY=sk-...
python3 calibrate_run.py   # dev 183×3=549 调用，~3-3.5 min
```

- [`walkthrough.md`](examples/openhands-feedback/walkthrough.md): Claude Code 完整对话脚本（你可以照这条对话在自己的 Claude Code 里复现）
- [`eval-design.md`](examples/openhands-feedback/eval-design.md): 跨 skill 共享载体（distill 写 principles，calibrate 写 calibration.per_judge[]）
- `graders/`: 3 个 step-aware judge prompts（含 {user_messages_json} + {trajectory_steps_json} 占位符）
- `runs/2026-05-07T04-30-00Z/`: 实跑产物（feature-diff / candidates / calibration_report）

**与 A 的差异：**

| | WildBench (A) | OpenHands (B) |
|--|--|--|
| 数据形态 | 单轮 chat + 人工 checklist | 多步 agent trajectory + 真人 binary |
| Skill 组合 | 单 skill (dynamic-rubric) | 跨 skill (distill + calibrate) |
| 推导风格 | Hypothesis-only | Data-induced |
| 运行模式 | 5 min 命令行一键 | Claude Code 对话 (~37 min) |
| 关键洞察 | rubric 派生稳定性 | silent-wrong 失败占 54%，delta < 40% 是数据本质 |

详细说明见 [`examples/openhands-feedback/README.md`](./examples/openhands-feedback/README.md)。

## 可选：不启动 claude 先跑一次 mock demo

想在对话之前先验证"真能跑出 TPR/TNR 数值"吗？

```bash
python3 skills/calibrate/scripts/calibrate.py --demo
```

预期输出：

```
[demo mode] using built-in mock dataset of 30 items
TPR=0.867 TNR=0.533 acc=0.7 n=30
Wrote calibration_dev.json
```

把 `judge_fn(item)` 换成你真实的 Anthropic / OpenAI 调用，就是真 judge 的校准骨架（和 `calibrate` 内嵌使用的是同一份脚手架）。

## 仓库结构

```
meta-eval-skills/
├── README.md
├── .claude-plugin/
│   └── plugin.json                            # plugin 清单
├── skills/                                    # 所有 skill 同级平铺
│   ├── meta-eval/
│   │   ├── SKILL.md                           # 入口主 skill（没头绪时先喊它）
│   │   ├── assets/
│   │   │   ├── eval-design.md                 # 核心载体（活设计档）schema
│   │   │   └── eval-report.md                 # 每次运行的快照 schema
│   │   └── scripts/
│   │       └── judge_runner.py                # 全 repo 共用的批量 judge 骨架
│   │                                          # （run_batch / swap_aggregate /
│   │                                          # tpr_tnr / bootstrap_ci）
│   │
│   ├── agent-triage/SKILL.md        # agent trace 失败聚类
│   ├── prompt-regression/SKILL.md   # prompt 版本 per-axis 对比
│   ├── rag-quality/SKILL.md         # RAG 三层评测
│   │
│   ├── bootstrap/
│   │   ├── SKILL.md                           # 冷启动 / 消化 failure_modes (双模式 dispatcher)
│   │   └── scripts/induce_principles.py       # data-induced 路径：TF-IDF + 凝聚聚类
│   ├── distill/SKILL.md             # 从标签蒸馏
│   ├── calibrate/
│   │   ├── SKILL.md                           # TPR/TNR 校准
│   │   └── scripts/calibrate.py               # --demo 模式的校准脚本骨架
│   ├── redteam/SKILL.md             # 攻击集 + ASR
│   ├── dynamic-rubric/                       # 分离式两阶段（strict-isolation）
│   │   ├── SKILL.md                          # Phase A 仅看 input 预生成 rubric → Phase B 冻结 rubric grader
│   │   ├── assets/
│   │   │   ├── rubric_derive.prompt.md       # Phase A meta-prompt 模板
│   │   │   └── rubric_grader.prompt.md       # Phase B grader 模板
│   │   └── scripts/derive_rubrics.py         # Phase A 入口（含 --demo 模式 + 静态信息隔离扫描）
│   └── judge-bundle/SKILL.md        # 可分发 bundle（交付类）
├── docs/
│   └── meta-eval-research-report.md           # 36 开源评测框架综述
├── tests/
│   ├── numeric_thresholds_discipline.py       # repo 开发过程的"单元测试"
│   │                                          # —— 静态扫描 SKILL/script 里
│   │                                          # 没附 source 标注的魔数
│   └── README.md                              # 本测试存在理由 + 修复指南
└── LICENSE
```

工作模式：**装上 plugin → 去自己的 eval 项目目录 → 启动 claude / cursor → 直接开始评测任务**。你的 `eval-design.md`、`graders/`、`runs/`、`dist/` 都落在你自己项目内，skill 在对话时被 `meta-eval` 主 skill 推荐装入。

## 不覆盖的场景

- **直接训练模型** —— 这是评测基础设施，不是训练
- **持续生产监控**（dashboard / 告警 / 自动重校准日程）—— 属于 MLOps，推荐 Arize / TruLens / Datadog LLM Observability / Braintrust
- **带版本号发布的公开 benchmark leaderboard** —— 本集合不涉及发布版本数值的约束；如需要，请自行锁定 prompt / 模型 / 评测集
- **agent harness 内嵌的实时信号栈**（loop hook / 延迟预算 / 降级 / loadtest）—— 属于工程系统设计，需要 4 个硬数字（loop 位置 / p99 / 成本 / 误差不对称）由你自己定，不能从数据自动推导，不在 meta-eval "教练" 定位内

## 贡献

新增 skill 的硬要求：

1. **自动从输入推导"评什么"**（如果只是 wrapper 就别做）
2. 尽量减少用户打断 —— 能自动就自动，不能自动决定的才问
3. 读 `eval-design.md` front-matter 了解当前状态
4. 跑完往对应命名空间（自建即可）写产出
5. 追一条 `history:`（`by` 用 kebab-case 真 skill name）；更新`next_skills_suggested:`（按 `skill` 字段 upsert）
6. 产出 `runs/<phase>/<ts>/report.md` 一次性快照
7. **所有写到 SKILL/script 里的数字阈值都要带来源标注**——见 `skills/meta-eval/SKILL.md` §"Numeric thresholds discipline" 的四类规则；提交前跑 `python3 tests/numeric_thresholds_discipline.py` 确保没引入新魔数
8. **遵守 Anthropic Skills 协议**——提交前跑 `python3 tests/skills_protocol_compliance.py`（或 `--summary-only`），保证 skill 目录可被 plugin runtime 正常加载；规则细节见下方

**新增 skill 的文件位置**：

```
skills/<name>/SKILL.md
skills/<name>/scripts/*.py        # 可选，skill 专属脚本
skills/<name>/assets/*            # 可选，skill 专属模板
```

### Anthropic Skills 协议（lint 强制）

`tests/skills_protocol_compliance.py` 把协议拍成 12 条机器可校验规则。CI / 贡献者本机各跑一次，违反即拒绝合并：

| 规则  | 内容                                                                              |
| --- | ------------------------------------------------------------------------------- |
| R1  | `skills/` 直接子项必须是目录                                                              |
| R2  | 每个 skill 目录必须含 `SKILL.md`（精确大小写）                                                  |
| R3  | `SKILL.md` 必须以 `---` 包裹的 YAML frontmatter 起步                                      |
| R4  | frontmatter 含非空 `name`                                                           |
| R5  | `name` 为 kebab-case：`^[a-z0-9]+(-[a-z0-9]+)*$`，≤ 64 字符                            |
| R6  | `name` 必须等于其所在目录名（plugin runtime 用目录名做 ID 解析）                                     |
| R7  | frontmatter 含非空 `description`，≤ 1024 字符                                          |
| R8  | repo 内所有 skill 的 `name` 全局唯一                                                     |
| R9  | `SKILL.md` body ≤ 500 行（超出请按 progressive disclosure 拆 `reference.md` / `assets/`） |
| R10 | 路径不允许 Windows 风格反斜杠（`scripts\foo.py`）                                            |
| R11 | `SKILL.md` 里所有相对引用（markdown 链接 `[..](..)`）必须真实存在                                  |
| R12 | `.claude-plugin/plugin.json`（若存在）必须合法 JSON 且含 `name` + `version`                  |

脚本仅用 stdlib，零依赖；输出 `--quiet` / `--summary-only` / `--json` 三种格式，方便 CI grep 或 GitHub Actions JSON 上报。脚本和模板就放在 skill 目录内，用相对路径引用 —— plugin 安装时会随 skill 一起被拷走，独立可用。

## License

MIT