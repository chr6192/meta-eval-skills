# Why `prompt-regression`：和 promptfoo 的区别在哪

新人最常困惑的一句：**"我改了 prompt 想知道好不好，promptfoo 不就是干这个的吗？这 skill 多此一举？"**

简短回答：promptfoo / DeepEval / Inspect AI 是"**跑评测**"的工具——前提是你**已经知道该测哪些维度**。`prompt-regression` 解决的是它们的上游问题：**"我不知道该测哪些维度"**。维度推完后，graders 直接导出去 promptfoo 跑 CI，两者不竞争。

下面把场景拆开讲清楚。

## 1. 为什么不能用一个 winrate

最朴素的对比是单一 winrate："v2 比 v1 好 60%"。但这个数字**没法指导下一步怎么改**：
- 不知道是哪些样本好、哪些样本差
- 不知道 v2 是"全面变好"还是"在 A 上变好但在 B 上变差"
- 看不到 **trade-off**

改 prompt 几乎总是按下葫芦浮起瓢：

| 用户改的 | 用户想优化 | 没意识到的 side effect |
|---|---|---|
| 加"不要编造事实" | 事实性 | 回答**完整性**下降（过度保守） |
| 加"语气专业" | 语气 | **亲和力**下降（用户感受疏远） |
| 加"用 markdown 列表" | 格式 | **散文表达力**降级（复杂答案被切碎） |

单一 winrate 把这些 trade-off 平均掉了——v2 在事实性赢、在语气输，加权后 0.55，没人能从 0.55 决定要不要上线。

**分维度**才能让 trade-off 浮出来。这一步不需要 meta-eval，promptfoo / DeepEval 都能做——只要你**知道要测哪些维度**。

## 2. 为什么需要"自动"推导 axes

用户能自己想到的 axes 通常只有 1-2 条——他改 prompt 时**显式想优化的维度**。但他**想不到**的有三类：

### A. Side-effect risk（最常被遗漏）

用户改了 A，没意识到 B 会被连带影响。上面那张表的右列就是 side effect。改 prompt 失败的主要原因是 side effect，但用户改的时候只盯着自己加的那条。

### B. 领域标准维度（用户对 eval 不熟）

LLM eval 圈有一些标准偏差点：verbosity bias（喜欢长答案）、sycophancy（迎合用户）、position bias（pairwise 时偏 A）。这些是 eval 工程师的常识，但产品工程师不知道。自动推导能把这些**默认轴**塞给用户。

### C. Prompt diff 暗示但用户没显式说的隐性约束

用户在 v2 加了一句"用 markdown 列表回答"——他**想**测格式，但这句话**隐含**了"不要写散文叙述"。如果不评散文叙述能力，复杂问题的解释力下降他不会察觉。

**"自动推导" 的定位**：帮用户列出他**自己列不出**的 3 类维度。这才是 promptfoo 等工具不做的部分。

## 3. 一个具体例子

用户做客服 chatbot：

```
v1: "你是客服助手，回答用户问题。"

v2: "你是客服助手。只能基于知识库内容回答；如果没有相关信息，
     回答'我不确定，建议联系人工客服'。语气专业、避免口语化。"
```

用户的真实意图：防止编造 + 加专业感。

**Step 1-2 自动推导 axes**：LLM 读 diff，归纳出 5 条：

| axis | grader | 来源 |
|---|---|---|
| 事实忠实度 | judge | v2 显式加 |
| 兜底回退合理 | rule（关键词） | v2 显式加 |
| 语气专业度 | pairwise | v2 显式加 |
| **回答完整性** | pairwise | **side effect**：过严可能空洞 |
| **不过度推卸** | rule | **side effect**：兜底语用太多 |

后两条是用户自己**列不出来的**——这是 axis 自动推导的核心增量。

**Step 5-6 跑完报告**：

```
事实忠实度        v2 winrate 0.78  CI [0.65, 0.89]   better ✓
兜底回退合理      v2 pass +18 pp                     better ✓
语气专业度        v2 winrate 0.62  CI [0.48, 0.76]   better ✓
回答完整性        v2 winrate 0.38  CI [0.26, 0.51]   WORSE ✗
不过度推卸        v2 触发兜底 32% (v1 8%)            WORSE ✗
```

**用户决策**：主要目标 3 条都达成，但 v2 太保守了——回答空洞 + 过度推卸人工。决定再改一版 v3，把"必须基于知识库"软化成"优先基于知识库；常识可补充"。

## 4. axes 推完之后怎么用（4 条路径）

axes 不是只服务于"本次对比"，它有 4 条具体使用路径：

1. **本次诊断**（5-10 分钟拿到决策）—— per-axis winrate + CI 表格让用户看到 trade-off，决定上线 / 再改一版 / 回滚。

2. **沉淀进 `eval-design.md` 长期复用** —— axes 写进 `prompt_regression:` 命名空间。下次同一条 prompt 链路再改（v2 → v3）→ axes 直接复用，不用再推。**第二次以后这个 skill 实际上是 promptfoo 风格的回归测试套**，axes 是它的 schema。

3. **转交 `calibrate` 升格为 calibrated principle** —— axes 是"对比维度"，只能告诉你 v2 vs v1 谁赢，没法对单条 output 说"pass / fail"。`calibrate` 拿 axes + 50 条人工标签 → TPR/TNR → 升格为 **calibrated principle**（pass/fail 二元 + 已校准）。升格后可绝对值评单条 output、可进 CI gate、可打包给外部。这是 prompt-regression 在 repo 链路里的**真正下游**——它是 calibrate 的"廉价上游"（不用先攒 50 条人工标签就能起步）。

4. **导出到 promptfoo / DeepEval 跑 CI** —— axes + grader prompts 直接导出成 promptfoo 配置挂在 PR 流水线。这是"meta-eval 推 + promptfoo 跑"的接力。

## 5. 反过来：什么时候**不需要**这个 skill

| 场景 | 用什么 |
|---|---|
| 改 prompt + **已经知道**该测哪些维度 | 直接用 promptfoo / DeepEval |
| 只想看"v2 比 v1 好不好"一个数字（不在乎 trade-off） | 单 pairwise judge 跑 winrate 就够 |
| 样本 < 5 条 | 肉眼看，统计意义不足 |
| stakes=low 的内部工具 prompt 调优 | 肉眼看 10 条够，不用建评测套 |
| 已经有完整 eval-design 的成熟项目 | 直接走 `calibrate` / `distill`；prompt 改动套 axes 复用就行 |

**真正的 sweet spot**：用户**第一次**给某条 prompt 链路建立"分维度 PR 体检"——他改了一版想立刻知道 5-10 分钟内的 trade-off，且**之前没有评测套**。第二次以后这个 skill 退化为"复用 axes 跑 promptfoo 风格回归"；第 N 次想升 production 就把 axes 推给 `calibrate` 升格。

## 一句话总结

- **为什么需要 axis 自动推导**：用户改 prompt 时只盯着自己加的那条维度，看不到 side effect、看不到领域标准维度、看不到 prompt diff 暗示的隐性约束——自动推导帮他列出**他自己列不出的轴**。
- **推完怎么用**：当次诊断（看 trade-off 定上线）→ 沉淀 eval-design 复用为回归套 → 转交 `calibrate` 升格为 principle → 导出 promptfoo 跑 CI。**axes 是 prompt-regression → calibrate 整条链路的廉价起点**，不是孤立产物。
