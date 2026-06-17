# META-AGENTS.md

> 双读者：
> 1. **高熵编码 agent**（Claude Code / Cursor / Codex / 其它）—— 迭代/维护本 repo 时的最高层 **不可违背** 红线。和本文件冲突时，**停下问维护者**，不得自行妥协。
> 2. **同事**—— 3 分钟读完就知道这 repo 要做什么 / 不做什么，要不要看下去。
>
> **细节都在 `skills/**/SKILL.md` 与 `docs/`**。本文件只装"最高层 + 指向性 + 已成结论"的东西。任何看起来像"再细一层"的解释都属于本文件越界——挪到对应 SKILL.md 里去。

---

## §1 这个 repo 是什么 / 不是什么（30 秒）

**是**：给"手上有 trace / 改了 prompt / RAG 答错 / 什么都没有"但**还不知道该评什么**的人，自动从其数据里推导出"该评什么"，并把校准 / 红队 / 蒸馏 / 打包做成按需深入的 skill。装进 Claude Code / Cursor 当 plugin 用。

**不是**：跑评测的工具（promptfoo / DeepEval / Ragas / Inspect AI 已经做得很好；本 repo 做的是它们绕开的那一段——"先帮你把要评的东西推出来"）。也不是训练框架 / MLOps 监控 / annotation UI / inference server / vector DB / 实验追踪后端——这些都有成熟生态，本 repo 不重造。

**电梯演讲入口**：[`README.md`](./README.md) 头屏 + [`skills/meta-eval/SKILL.md`](./skills/meta-eval/SKILL.md) §Triage 表。看完仍不清楚 → 看 [`docs/v0.7-design-talk.md`](./docs/v0.7-design-talk.md)。

---

## §2 不可动摇的核心 IP

这四条是 repo 立身之本，**MUST NOT** 在没有维护者显式批准时被改写或绕开：

1. **meta-first 推导**——任何 skill 必须先回答"该评什么"，再做 mechanism。直接对用户给定的 axis / metric 跑批就同质化为 wrapper。
2. **`eval-design.md` 是评测设计的唯一物理载体**——所有 skill 共享读写它（front-matter 机器可读 + body 推导叙事）。校准状态的唯一权威源是顶层 `calibration.per_judge[]`。MUST NOT 造第二个 source of truth，MUST NOT 把 `calibrated` 字段嵌回 `principles[]` / `axes[]` / `rag_layers[]`。Schema 见 [`skills/meta-eval/assets/eval-design.md`](./skills/meta-eval/assets/eval-design.md)。
3. **反模式硬约束**——见 [`skills/meta-eval/SKILL.md` §反模式](./skills/meta-eval/SKILL.md)（LLM 不能既合成 input 又生成 label / judge ≠ 被评 model / 二元 pass-fail 不用 Likert / 模型钉死版本号 / 等）。**任何修改触及那一节列出的红线都需要维护者 sign-off**，不要自行决定"放松一点也合理"。
4. **数字阈值四类规则**——见 [`skills/meta-eval/SKILL.md` §Numeric thresholds discipline](./skills/meta-eval/SKILL.md)。任何写到 SKILL / scripts 里的数字必须分类标注（A 算法超参 / B 统计约束 / C 认知治理约束 / D 默认 fallback），由 [`tests/numeric_thresholds_discipline.py`](./tests/numeric_thresholds_discipline.py) 静态扫描。**MUST NOT** 上调 baseline 来"绕过新引入的违规"——只能下调（修掉历史债时同 PR 下调）。

---

## §3 不做的场景（边界，不要扩张）

按 [`README.md` §不覆盖的场景](./README.md) 与 [`docs/v0.8-roadmap.md` §5](./docs/v0.8-roadmap.md) 的协商结论，本 repo **不做**：

- **直接训练模型** / RL 内核 / reward model 训练 —— 推 [trl](https://github.com/huggingface/trl) / [verl](https://github.com/volcengine/verl) / [OpenRLHF](https://github.com/OpenRLHF/OpenRLHF)
- **持续生产监控**（dashboard / 告警 / 自动重校准）—— 推 Arize / TruLens / Datadog LLM Observability / Braintrust
- **带版本号发布的公开 leaderboard** —— 要做请自行锁定 prompt / 模型 / 评测集
- **agent harness 内嵌的实时信号栈**（loop hook / p99 延迟 / 成本预算 / 误差不对称）—— 属工程系统设计，4 个硬数字不能从数据自动推导
- **inference server / vector DB / annotation UI / 实验追踪后端** —— 用 vLLM / SGLang / LlamaIndex / Label Studio / W&B / MLflow

v0.8 roadmap（BoN / 数据合成 / RL reward）是 **增量** 提案；未实装前不要把它们当成已交付能力写进 README / SKILL.md。

---

## §4 高熵 agent 的行为纪律

下列 pattern 是 lint 抓不到、但破坏性极大的高频踩坑。**MUST NOT**：

1. **引入第三方 Python 依赖**——所有 `skills/*/scripts/*.py` 与 `tests/*.py` 必须仅用 stdlib。这是 plugin "zero-install" 承诺的物理基础。
2. **批量重命名 / 删除 `skills/<name>/` 目录或其 `SKILL.md`**——目录名是 plugin runtime ID（协议规则 R6：`name == 目录名`），外部用户已 `/plugin install <name>` 引用了；属于破坏性发布，要走版本号 bump 并同步改 `.claude-plugin/plugin.json`。
3. **"顺手清理"未引用文件**——本 repo 多处用相对链接（README ↔ docs ↔ SKILL.md ↔ assets），删之前先 grep 引用图。
4. **在一个 commit / PR 里混合"功能修改 + 重命名 / 格式 / lint 修复"**——审 review 看不见真实变更，必须拆。
5. **把 SKILL.md / README 写成"待实现 / TODO 占位"当成已交付能力**——roadmap 性质内容只放在 `docs/v0.X-roadmap.md`。
6. **自行决定 `derivation_strategy`（hypothesis-only / data-induced / hybrid）**——这是 policy 层决策，归 [`skills/meta-eval/SKILL.md` §Derivation strategy](./skills/meta-eval/SKILL.md) 入口；子 skill 是 mechanism 层执行者，不自己改 strategy。

触及 §2 任一条或 §3 边界的修改，**必须先暂停并向维护者澄清**。

---

## §5 提交前必跑

```bash
python3 tests/run_all.py        # 默认 L1 lint + L2 smoke，零依赖、零成本
```

绿才能交付。详见 [`tests/README.md`](./tests/README.md)。

汇报修改时 **逐项** 说明：触及 §2 / §3 / §4 哪些条款；`run_all.py` 是否绿；是否新增了硬编码数字阈值（如有，附其分类与来源）。

---

## §6 维护者：如何把对话结论沉淀到本文件

1. 和 agent 自由对话拿多样性 action，选定要采纳的规则。
2. 把它写成 **MUST / MUST NOT** 一句话 + 一个 **破坏案例** + 一个可执行的 **检测方式**（lint / smoke / live test / review checklist）。三者缺一不可。
3. 如果检测方式是新 lint / smoke，**先**把 lint / smoke 加进 `tests/`，**再**把规则写入本文件——避免规则只能靠口头巡检。
4. 在合适的 § 下追加；如果不属于现有任何节，新建一节并在文首目录补一行。一旦发现某条规则的细节膨胀超过 2 行，把细节挪到对应 SKILL.md，本文件只留指针。
5. commit message 用 `meta-agents: <一句话>` 前缀，便于追溯哪些 commit 改过 agent 红线。
