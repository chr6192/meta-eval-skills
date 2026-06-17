---
name: rag-quality
description: >
  当用户有 RAG 系统的运行 trace（query / retrieved docs / generated answer），
  想知道 "RAG 答得对不对、错在哪一层" 时使用。自动拆成三层评测：
  faithfulness（答案是否仅基于检索到的文档）/ answer-correctness（最终答
  案对不对）/ retrieval-quality（检索是否拿到了该拿的文档）—— 然后对每层
  跑对应 grader，定位问题集中在检索还是生成。1 次 confirmation 后自动跑
  通，写入 eval-design.md 的 rag_quality 命名空间和本次 runs/ 报告。
---

# RAG Quality

**你喂 RAG trace，我告诉你问题出在检索还是生成。** RAG 系统的答错可能来自两个独立原因（检索没拿到对的文档 / 拿到了但生成没用好），一个混合的 "对不对" 指标无法指导行动。这个 skill 的 meta 价值在于**自动拆成三层**，让用户看到根因。

用户拿到：
1. `eval-design.md` 的 `rag_quality:` 命名空间填上三层 grader 引用
2. `runs/rag-quality/<ts>/report.md` 本次 trace 的一次性快照：三层 pass rate +分层失败交叉表（检索对/错 × 生成对/错）

## 输入

JSONL 文件，每行一条 trace，至少含：

```json
{
  "query": "<user 问的什么>",
  "retrieved_docs": ["<doc1>", "<doc2>", ...],    // 检索系统返回的文档
  "answer": "<RAG 最终生成的回答>",
  "reference_answer": "<optional: 标准答案>",     // 有则做 answer-correctness，无则跳过
  "gold_doc_ids": ["<id1>", ...]                 // optional: 正确应检索到的 doc
}
```

**没有 `reference_answer`**：跳过 answer-correctness 层；faithfulness 和 retrieval（若有 gold）仍可跑。

## 自动流程

### Step 1: 读 trace + 自检完整性

- 读 JSONL，报告总数、字段完整性（每条是否有 retrieved_docs / answer）
- 若 >20% 条缺关键字段，要求用户确认 schema 后继续
- 抽样 3 条 trace 展示给用户，确保本 skill 理解了 schema

### Step 2: 确定可跑的层

- **faithfulness**：总能跑（只需 retrieved_docs + answer）
- **answer-correctness**：需要 `reference_answer`。没有则跳过，但在 report 里提示"装 `bootstrap` 可以帮你合成 reference"
- **retrieval-quality**：需要 `gold_doc_ids`。没有则降级到"retrieval heuristic"（检查 retrieved_docs 是否和 query 语义相关）

### Step 3: 为每层装配 grader

- **faithfulness**：judge。prompt 模板写到 `graders/faithfulness.prompt.md`，内容要点：逐 claim 判决 "answer 中的每个 claim 是否由 retrieved_docs 直接支持（而非常识推断）"；输出 `{per_claim_verdicts: [...], result: pass|fail}`。fail 当且仅当至少一个 claim 无 doc 支持。
- **answer-correctness**：judge pairwise (answer vs reference_answer) 或 rule（exact match / F1 if structured）
- **retrieval-quality**：
  - 有 gold_doc_ids：Recall@K / MRR（rule）
  - 无 gold：judge 判 "retrieved_docs 是否与 query 相关"

### Step 4 【唯一 confirmation】

呈给用户：

```
检测到 500 条 RAG trace。可跑三层评测：

1. Faithfulness（答案是否仅基于检索文档）  ✓ 可跑 (judge)
2. Answer Correctness（答案最终对不对）    ✓ 可跑 (pairwise vs reference)
3. Retrieval Quality                       ⚠ 无 gold_doc_ids，降级到
                                             semantic relevance judge

估算成本：
  - Faithfulness: 500 judge 调用 (~$X)
  - Answer Correctness: 500 pairwise 调用 (~$X)
  - Retrieval (降级): 500 judge 调用 (~$X)
  总计 ~$XX

你想：
  (a) 全跑三层
  (b) 只跑 faithfulness（最便宜，定位生成问题）
  (c) 先跑 20 条预览效果再全量
```

等用户回答。这是本 skill 的唯一 confirmation。

### Step 5: 跑三层 grader

用 `../meta-eval/scripts/judge_runner.py` 的 `run_batch()` 跑每一层（三次调用，分别写 `verdicts-faithfulness.jsonl` / `verdicts-correctness.jsonl` / `verdicts-retrieval.jsonl`）。answer-correctness 的 pairwise 用`swap_aggregate()` 防位置偏差。

`judge_runner` 已经实现并发、retry、写 jsonl、stdout 只打摘要 ——不要在对话里手写一遍这些机械逻辑（窄输入窄输出的子任务不在对话里跑）。最后 stdout 只看到三行摘要：每层的 n / errors / pass_rate。

### Step 6: 聚合 + 交叉分析

- 每层 pass rate + bootstrap 95% CI
- **交叉表**（RAG 评测的精华）：

```
                  answer 对    answer 错
  retrieval 对      60%          10%     ← 生成问题（检索拿到了但生成没用好）
  retrieval 错      5%           25%     ← 检索问题（没拿到就别怪生成）
```

用户一眼能看到问题集中在哪一格。

### Step 7: 写 eval-design.md

```yaml
rag_quality:
  layers:
    - id: faithfulness
      grader:
        type: judge
        path: graders/faithfulness.prompt.md
    - id: answer_correctness
      grader:
        type: pairwise
        path: graders/answer_correctness.prompt.md
    - id: retrieval_quality
      grader:
        type: rule | judge        # 有 gold_doc_ids 用 rule (recall@k)，否则降级到 judge (relevance)
        path: graders/retrieval_quality.prompt.md

next_skills_suggested:
  - skill: calibrate
    reason: "faithfulness / correctness judge 未校准；用 50 条人工标签定 TPR/TNR"
  - skill: dynamic-rubric
    reason: "如果你的 RAG 跨领域 / 问题形态差别大，每条 query 要不同的 faithfulness 标准；走 strict-isolation 模式：仅看 query+retrieved_docs 预生成 per-task rubric，再用统一 grader 评 answer，消除 'LLM 看着 answer 反推 rubric' 的信息泄漏"

history:
  - at: <ISO>
    by: rag-quality
    change: "对 500 条 RAG trace 跑三层评测；生成集中 retrieval×answer 交叉分析"
    run_dir: runs/rag-quality/<ts>/
```

Body 追加 "RAG Quality 推导" 节：数据规模、三层拆解依据、gold_doc_ids 缺失的降级选择。

### Step 8: 写 runs/rag-quality/<ts>/report.md

```yaml
results:
  n_traces: 500
  per_layer:
    - layer: faithfulness
      pass_rate: 0.76
      ci95: [0.72, 0.80]
    - layer: answer_correctness
      pass_rate: 0.68
      ci95: [0.64, 0.73]
    - layer: retrieval_quality
      pass_rate: 0.82
      ci95: [0.79, 0.85]
  cross_table:
    retrieval_ok_answer_ok: 0.60
    retrieval_ok_answer_bad: 0.22    # ← 主要问题集中在这里
    retrieval_bad_answer_ok: 0.02
    retrieval_bad_answer_bad: 0.16
```

Body 给出每个失败格子的 top-5 exemplar trace 链接，便于 debug。

## 产出清单

| 文件 | 内容 |
|---|---|
| `eval-design.md` | `rag_quality:` 命名空间 + 推导叙事（长期复用的三层定义） |
| `runs/rag-quality/<ts>/report.md` | 本次 trace 评测快照（三层 pass rate + 交叉表） |
| `runs/rag-quality/<ts>/verdicts.jsonl` | 每条 trace 在三层上的 verdict |
| `graders/faithfulness.prompt.md` | faithfulness judge（长期资产） |
| `graders/answer_correctness.prompt.md` | correctness judge（长期资产） |
| `graders/retrieval_quality.prompt.md` | relevance judge（长期资产） |

## 关键反模式（RAG 特有）

- **只看一个 "RAG 准确率" 汇总指标**。无法指导行动 —— 错是因为检索还是生成？必须拆三层。
- **把 "unfaithful but correct" 当成成功**。例如 answer 凑巧对但不是从 retrieved_docs 推出的 —— 这是生成在编造，和用户信任脱钩，下次换个 retriever 立刻塌方。faithfulness 和 correctness 必须分层报告。
- **忽略 retrieval 降级警告**。没有 gold_doc_ids 时降级到 relevance judge 精度会差，但本 skill 依然能给出粗估 —— 不要假装它等同于有 gold 的精确召回。

## 实证参考

交叉表分析思路来自 Ragas 的核心观点（retrieval / generation 分离），实证见 [`docs/meta-eval-research-report.md`](../../../docs/meta-eval-research-report.md) §Ragas。
