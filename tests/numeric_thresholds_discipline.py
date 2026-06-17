"""Static lint: enforce §"Numeric thresholds discipline" in skills/

This script is a "unit test" for the *development process* of this repo,
not for runtime behavior. It scans SKILL.md and skills/**/scripts/*.py
to detect numeric thresholds that look like hidden hypothesis biases —
i.e., magic numbers introduced without (a) algorithm-adaptive default,
(b) statistical formula, (c) cognitive/governance citation, or
(d) explicit fallback marker.

Run as:

    python3 tests/numeric_thresholds_discipline.py

Exit code:
    0  = clean (zero violations, or violations ≤ --baseline)
    1  = violations found beyond --baseline; fix, whitelist, or
         raise --baseline (and explain why in the PR)
    2  = script error

The ``--baseline N`` knob exists to let CI gate on **regression** while
the ~5 historical magic-number debts (documented in tests/README.md)
get retired one by one. Without it, the lint would either need to be
silenced wholesale (loses the protection) or block every commit on
known-existing debts (annoying). With ``--baseline N``: any new
violation pushes the count above N and fails CI, while N pre-existing
ones are tolerated. After fixing one, lower N by one in the same PR.

Philosophy:

The §discipline (in skills/meta-eval/SKILL.md) classifies every numeric
threshold into one of four categories. This lint is the **inverse
projection** — it grep's the corpus for things that look like thresholds
and fails when they're missing the required justification annotation.

Heuristic (intentionally noisy on the side of false positives — better
to make a contributor click "whitelist this" than let an unjustified
magic number slip through):

  1. Find numeric tokens in specific syntactic contexts that look like
     thresholds (k=N, ≥N条, coverage ≥X%, "n=50 起步", etc.).
  2. Within ±N chars of each match, look for any keyword from
     SOURCE_KEYWORDS. If found → considered annotated, ok.
  3. If no annotation found → emit a violation with file:line + suggestion.
  4. Whitelist regions (in code blocks, version strings, dates, step
     numbers, etc.) are skipped.

This lint cannot prove a threshold is *correct* —— only that it carries
*some* justification annotation. Correctness is reviewer responsibility.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SCAN_GLOBS: list[str] = [
    "skills/**/SKILL.md",
    "skills/**/scripts/*.py",
    "skills/**/assets/*.md",
]

# 这些 path 永远跳过（生成产物 / 引用文档 / workspace demo）
SKIP_PATHS: list[str] = [
    "workspace/",
    "docs/",
    "tests/",
    ".venv",
    "node_modules",
]

# === 模式：什么样的数字"看起来像阈值" ===
# 每个 pattern 在文本中找到 → 视为 magic number 候选；
# 然后在 ±SOURCE_WINDOW 字符内必须有 SOURCE_KEYWORDS 之一。
THRESHOLD_PATTERNS: list[tuple[str, str]] = [
    (r"\bk\s*=\s*(\d+)\b", "k=N (cluster count)"),
    (r"\bmin[_-]?cluster(?:_size)?\s*=?\s*(\d+)\b", "min_cluster=N"),
    (r"\bn\s*=\s*(\d+)\b", "n=N (sample size)"),
    (r"\bsim_threshold\s*=\s*([0-9.]+)\b", "sim_threshold=X"),
    (r"\b(?:TPR|TNR|sensitivity|specificity)\s*[=≥>]\s*([0-9.]+)", "TPR/TNR threshold"),
    (r"≥\s*(\d+)\s*%", "≥N%"),
    (r">=\s*(\d+)\s*%", ">=N%"),
    (r"≥\s*(\d+)\s*(?:条|个)", "≥N 条/个"),
    (r"<\s*(\d+)\s*%", "<N% threshold"),
    (r"\bcoverage\b[^.\n]{0,40}?(\d+(?:\.\d+)?)\s*%?", "coverage threshold"),
    (r"(\d+(?:\.\d+)?)\s*%\s*(?:阈值|threshold|cutoff)", "X% 阈值"),
    (r"(\d+)\s*条\s*(?:principle|标签|样本|cluster|簇|trace)", "N 条 X 起步/阈值"),
    (r"\bMin[\s_-]?(?:cluster|sample|count)\b[^.\n]{0,30}?(\d+)", "Min X = N"),
    (r"\b(?:起步|至少|不少于|超过|低于)\s*(\d+)\s*(?:条|个|%)", "至少/超过 N"),
    (r"\bdefault[=:]\s*(\d+(?:\.\d+)?)", "default=N param"),
]

# 找到 magic number 后，在 ±SOURCE_WINDOW 字符内任一关键词出现 → 视为已标 source
SOURCE_WINDOW = 350

SOURCE_KEYWORDS: list[str] = [
    # 显式声明
    "source:", "source =", "**source**",
    "来源", "出处",
    # 已知的认知/统计 prior 引用
    "miller", "kappa", "binomial", "wilson", "rogan-gladen",
    "elbow", "silhouette", "kneedle",
    # 已知的实证综述/框架引用（说明数字是从哪里来的）
    "rewardbench", "anthropic", "helm", "inspect ai", "hamel", "ragas",
    "convention from",
    # 元方法论标签
    "fallback", "auto", "needs_review", "via",
    "overridden_default", "cognitive_constraint",
    "认知约束", "实证", "公式化", "倒推",
    # 自适应字段名
    "miller_capped_k", "size_elbow", "auto_k_recommended",
    "min_cluster_pct", "k_max",
    # 数学表达式
    "bootstrap ci", "ci 半宽", "ci width",
]

# === 白名单：上下文里有这些信号则跳过（不视为 magic number） ===
WHITELIST_CONTEXT_PATTERNS: list[str] = [
    r"^\s*#+\s.*?\d",                      # markdown header 含数字（## 1. ...）
    r"^\s*\d+\.\s",                        # 有序列表
    r"^\s*-\s",                            # 无序列表（排除 list 项前缀）
    r"\d{4}-\d{2}-\d{2}",                  # 日期
    r"\bv\d+(?:\.\d+)?\b",                 # 版本号 v0 / v1.2
    r"https?://",                          # URL
    r"^\s*\|",                             # 表格行
    r"```",                                # 代码块边界
    r"\bChapter\b|\bStep\s+\d+",           # 章节序号
    r"^\s*```",                            # fenced code
    r"^\s*#",                              # python comment
]

# 整行如果纯描述性（没真在做"阈值"语义），跳过
LINE_SKIP_PATTERNS: list[str] = [
    r"^\s*#",                              # python 注释行
    r"```\w*$",                            # 代码 fence 标记
    r"^\s*//",                             # 万一有 c 风格注释
]


@dataclass
class Violation:
    file: Path
    line_no: int
    column: int
    snippet: str
    matched_text: str
    pattern_label: str
    suggestion: str


def is_in_code_block(lines: list[str], line_idx: int) -> bool:
    """Return True if line at line_idx is inside a fenced ``` block.

    Counts ``` markers from start. Code blocks contain implementation
    details; aggressively whitelisting them avoids ASCII-art histograms,
    JSON examples, etc. flagging.
    """
    in_block = False
    fence_pattern = re.compile(r"^\s*```")
    for i in range(line_idx):
        if fence_pattern.match(lines[i]):
            in_block = not in_block
    return in_block


def context_around(lines: list[str], line_idx: int, char_radius: int) -> str:
    """Concatenate text within char_radius chars before/after the line."""
    start = line_idx
    chars_before = 0
    while start > 0 and chars_before < char_radius:
        chars_before += len(lines[start - 1])
        start -= 1
    end = line_idx + 1
    chars_after = 0
    while end < len(lines) and chars_after < char_radius:
        chars_after += len(lines[end])
        end += 1
    return "\n".join(lines[start:end])


def context_has_source(context: str) -> bool:
    """Check if any SOURCE_KEYWORDS appears in the context window."""
    low = context.lower()
    return any(kw.lower() in low for kw in SOURCE_KEYWORDS)


def line_is_whitelisted_context(line: str) -> bool:
    """Quick reject: header / list-item / pure URL line."""
    return any(re.search(p, line) for p in WHITELIST_CONTEXT_PATTERNS)


def line_is_skipped(line: str) -> bool:
    """Skip pure noise lines."""
    return any(re.search(p, line) for p in LINE_SKIP_PATTERNS)


def scan_file(path: Path) -> list[Violation]:
    text = path.read_text(errors="replace")
    lines = text.splitlines()
    violations: list[Violation] = []
    seen_locations: set[tuple[int, int]] = set()

    for line_no, line in enumerate(lines, start=1):
        if line_is_skipped(line):
            continue
        if is_in_code_block(lines, line_no - 1):
            continue
        if line_is_whitelisted_context(line):
            continue

        for pat, label in THRESHOLD_PATTERNS:
            for m in re.finditer(pat, line, flags=re.IGNORECASE):
                key = (line_no, m.start())
                if key in seen_locations:
                    continue
                ctx = context_around(lines, line_no - 1, SOURCE_WINDOW)
                if context_has_source(ctx):
                    continue
                seen_locations.add(key)
                violations.append(
                    Violation(
                        file=path,
                        line_no=line_no,
                        column=m.start() + 1,
                        snippet=line.strip()[:200],
                        matched_text=m.group(0),
                        pattern_label=label,
                        suggestion=suggest_fix(label),
                    )
                )
    return violations


def suggest_fix(label: str) -> str:
    """Per-label hint pointing to the discipline category."""
    if "k=" in label or "min_cluster" in label or "sim_threshold" in label:
        return (
            "[class A: algorithm hyperparam] should be auto-derived (elbow / "
            "ratio of corpus size / silhouette). If hard-coded, mark as "
            "'fallback' and provide --auto override."
        )
    if "TPR" in label or "TNR" in label or "n=" in label:
        return (
            "[class B: statistical] derive from target CI / power; cite "
            "binomial / Wilson / Rogan-Gladen. Annotate with 'binomial CI ±X% "
            "at p=0.5 → n>=N'."
        )
    if "条" in label or "起步" in label:
        return (
            "[class C: cognitive/governance] cite source — Miller 7±2, Cohen's "
            "kappa empirical drop, or stakes-based governance rule. Annotate "
            "with `cognitive_constraint:` field."
        )
    if "%" in label or "coverage" in label:
        return (
            "[class A or D: adaptive or fallback] consider relative-to-baseline "
            "(corpus mean × multiplier) or distribution quantile (P25/P50). If "
            "fallback constant, mark `needs_review: true` in numeric_thresholds."
        )
    if "default=" in label:
        return (
            "[class D: fallback default] must be overridable from data; record "
            "actual value used in eval-design.md > numeric_thresholds with source."
        )
    return "annotate with source / Miller / fallback / auto / convention from / etc."


def should_scan(path: Path) -> bool:
    rel = str(path.relative_to(REPO_ROOT))
    return not any(skip in rel for skip in SKIP_PATHS)


def collect_files() -> list[Path]:
    files: set[Path] = set()
    for pattern in SCAN_GLOBS:
        for p in REPO_ROOT.glob(pattern):
            if p.is_file() and should_scan(p):
                files.add(p)
    return sorted(files)


def format_violation(v: Violation) -> str:
    rel = v.file.relative_to(REPO_ROOT)
    return (
        f"{rel}:{v.line_no}:{v.column}\n"
        f"  matched: {v.matched_text}  ({v.pattern_label})\n"
        f"  context: {v.snippet}\n"
        f"  fix: {v.suggestion}\n"
    )


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--quiet", action="store_true", help="suppress per-violation context"
    )
    p.add_argument(
        "--summary-only", action="store_true", help="just count violations"
    )
    p.add_argument(
        "--show-source-keywords",
        action="store_true",
        help="print recognized source keywords and exit",
    )
    p.add_argument(
        "--baseline",
        type=int,
        default=0,
        help=(
            "tolerate up to N pre-existing violations (exit 0 if "
            "len(violations) <= N). Use to gate on REGRESSION while "
            "historical debt is retired. See module docstring."
        ),
    )
    args = p.parse_args()

    if args.show_source_keywords:
        print("SOURCE_KEYWORDS recognized as 'this number has a justification':")
        for kw in SOURCE_KEYWORDS:
            print(f"  - {kw}")
        return 0

    files = collect_files()
    print(f"scanning {len(files)} files...", file=sys.stderr)

    all_violations: list[Violation] = []
    for f in files:
        all_violations.extend(scan_file(f))

    n_viol = len(all_violations)
    over_baseline = n_viol > args.baseline

    if args.summary_only:
        if args.baseline > 0:
            print(f"violations: {n_viol} (baseline: {args.baseline})")
        else:
            print(f"violations: {n_viol}")
        return 1 if over_baseline else 0

    if all_violations:
        print()
        print("=" * 72)
        print(
            f"NUMERIC THRESHOLDS DISCIPLINE: {len(all_violations)} violation(s)"
        )
        print("=" * 72)
        print()
        print(
            "These numeric thresholds appear without a nearby justification "
            "keyword. They may be hidden hypothesis biases. Either:"
        )
        print("  (a) annotate with source (Miller / kappa / binomial / etc.)")
        print("  (b) add 'fallback' / 'auto' / 'needs_review' marker")
        print(
            "  (c) cite a known framework (RewardBench / HELM / Anthropic / "
            "Hamel etc.)"
        )
        print(
            "  (d) extend SOURCE_KEYWORDS in this script if a new "
            "justification kind is legitimate"
        )
        print()
        print("see skills/meta-eval/SKILL.md §'Numeric thresholds discipline'")
        print()

        for v in all_violations:
            if args.quiet:
                rel = v.file.relative_to(REPO_ROOT)
                print(f"{rel}:{v.line_no}:{v.column}  {v.matched_text}  ({v.pattern_label})")
            else:
                print(format_violation(v))
        if not over_baseline:
            print(
                f"\n{n_viol} violation(s) within --baseline {args.baseline}; "
                "no regression. Retire them one PR at a time and lower the "
                "baseline accordingly.",
                file=sys.stderr,
            )
            return 0
        if args.baseline > 0:
            print(
                f"\n{n_viol} violation(s) > --baseline {args.baseline}; "
                "regression detected.",
                file=sys.stderr,
            )
        return 1
    else:
        print("all numeric thresholds annotated; discipline holds.", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
