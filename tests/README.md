# tests/

这个目录放的是 **meta-eval-skills 自己的元评测**。不是给"用 meta-eval-skills 做评测的用户"跑的，而是给**给 SKILL/scripts 做修改的 contributor** 跑的，确保 hypothesis 偏置不会偷偷塞回默认值、信息隔离护栏不会被悄悄放松、task↔rubric 绑定算法不会被静默改变。

## 三层金字塔（lint → smoke → live）

| 层  | 测什么                          | 怎么做                | 速度 / 成本 | 何时跑           | 文件                                 |
|-----|---------------------------------|-----------------------|-------------|------------------|--------------------------------------|
| L1  | repo-wide 静态规则              | 文本扫描 / AST        | ~0.5s, $0   | 每次提交         | `*_compliance.py` / `*_discipline.py` |
| L2  | per-skill 接口契约              | mock LLM + unittest   | ~5s, $0     | 每次提交         | `smoke_<skill>.py`                   |
| L3  | per-skill 真模型行为            | 真 LLM + Wilson CI    | 分钟级, $   | 发版前 / 按需    | `live/live_<skill>.py`               |

每一层都覆盖前一层覆盖不到的失败模式，反过来也成立 ——

- L1 抓不到「prompt 模板里 `{answer}` 改成了 `{ans}` 但 Forbidden 列表没同步」这种**接口契约**问题；那是 L2 的事。
- L2 抓不到「prompt 静态合法但模型自由发挥写出 6 条 criteria 违反 Miller 上限」这种**真模型行为**问题；那是 L3 的事。
- L3 抓不到「`task_id_for` 算法从 sha256 偷偷改成 md5 导致历史 rubrics 全失联」这种**纯静态对比**问题；那是 L1 的事。

不要把任何一层的能力越界外推。L1 + L2 跑通 ≠ "评测器没问题"；它只意味着"**给定任何模型**，我们的 scaffold 是对的"。模型本身好不好得 L3 才知道。

## 一键入口

```bash
# 默认：L1 + L2（不花钱，CI 友好）
python3 tests/run_all.py

# 单独跑某层
python3 tests/run_all.py --layer lint
python3 tests/run_all.py --layer smoke
python3 tests/run_all.py --layer live    # 需要 LIVE_LLM=1 + 模型 + 预算

# 全跑（live 会自动跳过未启用的）
python3 tests/run_all.py --layer all
```

每个测试文件**也单独可跑**（与原有风格一致）：

```bash
python3 tests/skills_protocol_compliance.py
python3 tests/numeric_thresholds_discipline.py
python3 tests/smoke_dynamic_rubric.py -v
python3 tests/smoke_calibrate.py -v
```

零外部依赖（stdlib + `unittest`）。

---

## L1：静态 lint（已有 2 条）

### `skills_protocol_compliance.py`

扫 `skills/**/SKILL.md` 是否符合 Anthropic 插件可安装协议（frontmatter 必填字段、目录结构、命名一致性、跨 skill 引用合法性等）。这条 lint 保的是「这个 repo 的 skill 能装进 Cursor / Claude Desktop 不出问题」。

```bash
python3 tests/skills_protocol_compliance.py
```

### `numeric_thresholds_discipline.py`

`skills/meta-eval/SKILL.md` §"Numeric thresholds discipline" 把所有写到 SKILL/scripts 里的数字阈值分成四类，每类有不同的标注义务：

| 类别 | 处理义务 |
|---|---|
| A. 算法超参 | 必须自适应（elbow / 比例 / silhouette）；硬编码只能作为 fallback |
| B. 统计约束 | 必须公式化（从目标 CI 倒推） |
| C. 认知/治理约束 | 必须引用来源（Miller / kappa / 监管） |
| D. 默认 fallback | 必须可被数据 override，并标 needs_review |

这条 lint 是 §discipline 的**反向投影** —— 它静态扫描 `skills/**/SKILL.md`和 `skills/**/scripts/*.py`，找看起来像阈值的数字（`k=N`、`≥N%`、`≥N 条`、`coverage X%`、`default=X` 等），如果**附近 ±350 字符内没有任何"已知来源标注关键词"**，就 flag 为可能的 hidden magic number。

它 cannot prove 一个阈值的值是对的，只能 prove 它**带了某种解释**。判断"解释合不合理"是 reviewer 的责任。

```bash
python3 tests/numeric_thresholds_discipline.py
python3 tests/numeric_thresholds_discipline.py --summary-only
python3 tests/numeric_thresholds_discipline.py --show-source-keywords
python3 tests/numeric_thresholds_discipline.py --quiet

# Regression-only gate (CI-friendly): tolerate up to N pre-existing
# violations; anything beyond → exit 1.
python3 tests/numeric_thresholds_discipline.py --baseline 4
```

`run_all.py` invokes this lint with `--baseline 4` (the count of historical magic-number debts at the time of writing). When a debt is retired, lower `NUMERIC_BASELINE` in `tests/run_all.py` in the same PR. This way new violations always fail CI, while known existing ones don't block every commit.

#### 看到违规怎么修

每条违规会附"分类 + 建议"。决策树：

```
这个数字是？
├── 算法超参（k / min_cluster / sim_threshold / 截断 / 步长）
│   → 改为 auto 模式，写死值降级为 --k=8 这样的手动覆盖入口
│   → 在 docstring/注释里说明 auto 用什么判据（elbow / 比例 / silhouette）
│
├── 统计约束（最小 n / 目标 TPR/TNR / CI 宽度）
│   → 写出从目标性质倒推的公式
│   → 例: "binomial CI ±10% at p=0.5 → n>=96"
│
├── 认知/治理约束（principle 数 / 类数上限 / 二元 vs Likert）
│   → 在出现处一句话引用来源（Miller 7±2 / Cohen kappa / 监管）
│   → 在 numeric_thresholds 里加 cognitive_constraint 字段
│
├── 默认 fallback（默认 TPR≥0.8 / 默认基线倍数）
│   → 标 fallback / convention from / needs_review
│   → 在 eval-design.md > numeric_thresholds 里 source 字段标注
│
└── 这其实不是 magic number（举例 / 序号 / 数据集名 / 版本号）
    → 改写让上下文清楚（"举例" / "示例值" / 加白名单上下文模式）
    → 或者扩 SOURCE_KEYWORDS 列表（如果是新的合法注解形式）
```

#### lint 自己的局限

- **基于关键词上下文匹配**，会有假阳性 —— 同一行有 "Miller" 但讨论的不是这个数字时也会通过。修复办法：用更精准的注解形式（如 `# source:` inline comment）让 reviewer 一眼能分辨
- **不证明数字正确**，只证明"附了某种解释"。乱写 "fallback" 也能通过
- **pattern 不全**。新的语法形式（如 "限定到 N 个之内"）需要 contributor 扩 `THRESHOLD_PATTERNS`
- **白名单维护成本**。markdown header / 序号 / 表格行 / 代码 fence 都需要白名单；新加 SKILL.md 时可能误伤

#### 当前状态（基线 / 已知债务）

跑这条 lint，目前会报若干条违规 —— 这是 lint 上线时 repo 已存在的"魔数债务"。按本 lint 的精神，应该作为 follow-up 任务消化（每条修一个 PR）。具体清单见脚本输出。

#### 怎么扩这条 lint

1. **新加阈值 pattern**：编辑 `THRESHOLD_PATTERNS` 列表
2. **新加合法的 source 注解形式**：编辑 `SOURCE_KEYWORDS`
3. **新加白名单上下文**：编辑 `WHITELIST_CONTEXT_PATTERNS`
4. **改窗口大小**：调 `SOURCE_WINDOW`（默认 350 字符；过大会让远处的"Miller" 错误覆盖近处的魔数；过小会漏检间接引用）

每次扩 lint 都应该跑一遍 `--summary-only` 确保不引入回归。

---

## L2：smoke（per-skill mock 测试）

每个 skill 一个 `smoke_<skill>.py`，覆盖**接口契约**：CLI / 模块函数被外部正确调用时是否符合文档承诺。**全部用 mock LLM**，不调真模型，不写网络，不读 API key。

设计原则：

- 用 stdlib `unittest`，与 L1 风格一致，零外部依赖
- 每个文件都能 `python3 tests/smoke_X.py` 单独跑
- 测**契约**而非**质量**：mock 的输出形状对就行，不评判它"好不好"
- **Negative test 是核心**：尤其要验证静态护栏（如 isolation check）在被绕过 / 改写时**仍然能拒掉**——这种回归最容易悄悄发生

### 现有 smoke 文件

#### `smoke_dynamic_rubric.py`

覆盖 dynamic-rubric skill 的 derive_rubrics.py 脚本：

| 测试类                          | 测什么                                                                       |
|--------------------------------|------------------------------------------------------------------------------|
| `TestDeriveDemoSmoke`           | `--demo` 跑通；产出三件套（rubrics-index.jsonl / rubrics/ / derive-meta.json） |
| `TestStrictIsolationNegative`   | derive prompt 含 `{answer}` / `{output}` / `answer:` 等被静态扫描拒掉（exit 2 + REFUSING TO RUN） |
| `TestTaskIdStability`           | `task_id_for` 契约：item['id'] 优先；fallback 是 sha256(input)[:12]；同 input 同 id |
| `TestRubricSchemaBounds`        | rubric 数 2..5 通过；1/6 拒掉；空 rubric 作为 under-specified 接受           |
| `TestStaticIsolationCheckUnit`  | `static_isolation_check` 单元级行为（每个 forbidden field 都被捕；不误伤"answer with"等动词） |

这是本次 dynamic-rubric 重构能否长期不退化的命脉 —— 任何人改 FORBIDDEN 列表 / 改顺序 / 改 task_id 算法 / 改 schema 上下界，都会立刻在这里红。

#### `smoke_calibrate.py`

覆盖 calibrate skill 的 calibrate.py 脚本：

| 测试类                  | 测什么                                                                |
|------------------------|----------------------------------------------------------------------|
| `TestCalibrateDemoSmoke` | `--demo` 跑通 + 输出 schema；`--bootstrap` 加 accuracy_ci_95         |
| `TestCalibrateMath`     | TPR/TNR 公式契约：完美 judge → tpr=1, tnr=1；always-Pass judge → tpr=1, tnr=0 |
|                         | FalsePass / FalseFail 分类不被互换；rogan_gladen 单位区间夹紧         |

后面这块单元测试是为了防止"小重构"悄悄把 TPR 和 TNR 调换 —— 历史上 calibrate 类项目最常见的隐形 bug 之一。

### 怎么加新 smoke 测试

```bash
# 模板：tests/smoke_<your-skill>.py
#   - import 该 skill 的 scripts/<your_script>.py 作为 module
#   - 至少一个 TestXxxDemoSmoke：跑 --demo，断言产物存在
#   - 至少一个 negative：故意触发静态护栏，确认拒掉
#   - 单元测试 pure-functions（task_id 类的 schema / 解析器）
#   - 不需要在 run_all.py 里手动注册 —— glob smoke_*.py 自动发现
```

测试边界：

- **测了** ✓：CLI 接口 / 模块函数契约 / 静态护栏的拒绝路径 / 输出 schema
- **没测** ✗：真模型生成的内容质量 / SKILL.md 文档准确性 / 跨 skill 集成

---

## L3：live（真模型行为，默认 skip）

`tests/live/` 下的测试**调真 LLM、花真钱**。详见 [`tests/live/README.md`](live/README.md)。

简单说：

```bash
# 默认（不设 LIVE_LLM=1）→ 全部 skip，安全
python3 tests/live/live_dynamic_rubric.py    # → "skipped"

# 显式启用（必须四个 env 都给）
LIVE_LLM=1 \
  LIVE_LLM_MODEL=claude-sonnet-4-20250514 \
  LIVE_LLM_BUDGET_USD=0.20 \
  ANTHROPIC_API_KEY=... \
  python3 tests/live/live_dynamic_rubric.py -v
```

要求：

- 模型必须**钉死全版本**（aliases 如 `claude-sonnet-4` 拒跑）
- 必须给**预算上限**，超了 `RuntimeError` 中止
- 用 **Wilson 95% CI** 做**概率断言**（不是 point-equal）
- **自带 LLM client**：`_live_helpers.py` 故意不 import anthropic / openai 以保持 repo 零依赖

---

## 一句话总结

> L1 是 contract 测试（"我们的代码内部一致"），L2 是 interface 测试（"给任何模型都不会用错"），L3 是 behavior 测试（"和**这个**模型一起用真的有效"）。同一个 PR 该跑 L1 + L2，发版前再跑 L3，混着用既费钱又看不准。
