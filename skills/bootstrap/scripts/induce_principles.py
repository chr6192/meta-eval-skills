"""Data-induced principle 候选归纳（纯 stdlib，无 sklearn / numpy 依赖）

读用户提供的 evaluator-side 元数据语料（per-input checklist /
rubric / 评测描述等），跑 TF-IDF + 凝聚式层次聚类，涌现 K 个簇。
每簇输出：size + top-N TF-IDF tokens + 3 个 exemplar items。

接到 bootstrap 的 hybrid / data-induced 流程里。脚本输出供
执行者读完做命名 → 候选 principle。

## 数字驱动设计（遵循 meta-eval §"Numeric thresholds discipline"）

本脚本所有数字阈值要么 (a) 由数据自适应得出 (b) 显式标注为算法超参
fallback。**没有"凭经验定的"魔数**。

| 阈值 | 默认行为 | 数据驱动方式 |
|---|---|---|
| k（簇数）         | `--k auto` | 跑 k=k_max（默认 15）后按 size 降序，找 size 长尾的 elbow（一阶差分极值）取作 k；保留 ≤ Miller 7±2 的认知约束作上限警告 |
| min_cluster_size | `--min-cluster auto` | corpus_size × `--min-cluster-pct`（默认 1%），下限 10。绝对值 100 是 1% × 10000 的 fallback |
| sim_threshold    | 0.05 | 算法超参 fallback；assign 时低于此阈值的 item 不归入任何簇（成为噪声） |

约束（meta-eval/SKILL.md §反模式）：
- 本脚本**不调用 LLM**；归纳是聚类驱动的，命名留给执行者
- 不合成新 input / label；只在已有 evaluator 元数据上做 unsupervised
  topic discovery
- 用纯 stdlib，避免给用户额外加依赖

输入 corpus 格式（任选其一）：
- JSONL：每行一个对象，--field 指定从哪个字段取文本（如 checklist 是
  list 时会展开成多行）
- 纯文本：每行一个 item

用法：

  # 全自动：k 与 min-cluster 都自适应
  python induce_principles.py \\
    --corpus wildbench/v2.jsonl --field checklist \\
    --run-dir runs/bootstrap/<ts>/induce/

  # 手工覆盖（仅用于复现已有 induce_run；具体数字 6/30 是历史 fallback，
  # 不代表推荐值；推荐总是 --k auto）
  python induce_principles.py --corpus rubric.txt \\
    --k 6 --min-cluster 30 \\
    --run-dir runs/bootstrap/<ts>/induce/
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# 高频功能词（评测领域 + 通用英语）。stopwords 选小而保守；
# 评测领域词像 "response" / "answer" 留下让用户人工裁剪。
STOPWORDS: set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "do",
    "does", "for", "from", "has", "have", "in", "is", "it", "its", "of",
    "on", "or", "that", "the", "this", "to", "was", "were", "will", "with",
    "without", "if", "any", "all", "each", "every", "both", "either",
    "neither", "not", "no", "should", "would", "could", "can", "may",
    "might", "must", "ai", "user", "user's", "ais",
}

TOKEN_RE = re.compile(r"[a-zA-Z][a-zA-Z\-']{2,}")


@dataclass
class Item:
    text: str
    source_id: str = ""
    tokens: list[str] = field(default_factory=list)
    tf: dict[str, float] = field(default_factory=dict)
    norm: float = 0.0


def tokenize(text: str) -> list[str]:
    return [
        t.lower()
        for t in TOKEN_RE.findall(text)
        if t.lower() not in STOPWORDS and len(t) >= 3
    ]


def load_corpus(corpus_path: Path, field_name: str | None) -> list[Item]:
    items: list[Item] = []
    text_str = corpus_path.read_text()
    if corpus_path.suffix in (".jsonl", ".json"):
        for ln, line in enumerate(text_str.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            value = obj.get(field_name) if field_name else line
            sid = str(obj.get("id") or obj.get("session_id") or ln)
            if isinstance(value, list):
                for sub_idx, sub in enumerate(value):
                    if not isinstance(sub, str):
                        continue
                    items.append(Item(text=sub, source_id=f"{sid}#{sub_idx}"))
            elif isinstance(value, str):
                items.append(Item(text=value, source_id=sid))
    else:
        for ln, line in enumerate(text_str.splitlines()):
            line = line.strip()
            if line:
                items.append(Item(text=line, source_id=str(ln)))
    return items


def compute_tfidf(items: list[Item]) -> tuple[dict[str, float], list[str]]:
    """Compute TF-IDF for each item; populate item.tf and item.norm.

    Returns (idf, vocab).
    """
    df: Counter = Counter()
    for it in items:
        it.tokens = tokenize(it.text)
        for tok in set(it.tokens):
            df[tok] += 1
    n = len(items)
    idf = {tok: math.log((n + 1) / (cnt + 1)) + 1.0 for tok, cnt in df.items()}
    vocab = sorted(idf.keys())

    for it in items:
        tf_count: Counter = Counter(it.tokens)
        if not tf_count:
            it.tf = {}
            it.norm = 0.0
            continue
        max_tf = max(tf_count.values())
        weights: dict[str, float] = {}
        for tok, c in tf_count.items():
            weights[tok] = (0.5 + 0.5 * c / max_tf) * idf.get(tok, 0.0)
        it.tf = weights
        it.norm = math.sqrt(sum(w * w for w in weights.values()))
    return idf, vocab


def cosine(a: dict[str, float], a_norm: float, b: dict[str, float], b_norm: float) -> float:
    if a_norm == 0 or b_norm == 0:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    s = 0.0
    for tok, w in a.items():
        bw = b.get(tok)
        if bw is not None:
            s += w * bw
    return s / (a_norm * b_norm)


@dataclass
class Cluster:
    members: list[int]
    centroid: dict[str, float]
    centroid_norm: float

    def add(self, idx: int, item: Item) -> None:
        size = len(self.members)
        merged: dict[str, float] = {}
        for tok, w in self.centroid.items():
            merged[tok] = w * size
        for tok, w in item.tf.items():
            merged[tok] = merged.get(tok, 0.0) + w
        new_size = size + 1
        for tok in merged:
            merged[tok] /= new_size
        self.centroid = merged
        self.centroid_norm = math.sqrt(sum(w * w for w in merged.values()))
        self.members.append(idx)


def induce(
    items: list[Item],
    k: int,
    sim_threshold: float = 0.05,
    seed_budget: int = 64,
) -> list[Cluster]:
    """Greedy seeded k-means-ish clustering.

    1. Pick `seed_budget` items as candidate seeds (sample uniformly).
    2. Iteratively pick the seed least similar to existing seeds until k.
    3. Assign each item to its nearest seed (cosine similarity).
    4. Recompute centroids; reassign once.

    Complexity: O(n * k) per pass. (Example only, for the WildBench
    demo: n=11k k=8 → ~90k ops, 2 passes ≈ instant. Both numbers here
    are illustrative, not defaults — defaults are k_max=15 with elbow
    auto-selection.)
    """
    n = len(items)
    if n == 0 or k <= 0:
        return []
    k = min(k, n)

    step = max(1, n // seed_budget)
    candidate_seeds = list(range(0, n, step))[:seed_budget]
    seeds: list[int] = [candidate_seeds[0]]
    seed_centroids: list[tuple[dict[str, float], float]] = [
        (items[seeds[0]].tf, items[seeds[0]].norm)
    ]
    for _ in range(k - 1):
        best_idx = None
        best_min_sim = math.inf
        for cand in candidate_seeds:
            if cand in seeds:
                continue
            sims = [
                cosine(items[cand].tf, items[cand].norm, c, cn)
                for c, cn in seed_centroids
            ]
            min_sim = max(sims) if sims else 0.0
            if min_sim < best_min_sim:
                best_min_sim = min_sim
                best_idx = cand
        if best_idx is None:
            break
        seeds.append(best_idx)
        seed_centroids.append((items[best_idx].tf, items[best_idx].norm))

    clusters: list[Cluster] = [
        Cluster(members=[], centroid=dict(items[s].tf), centroid_norm=items[s].norm)
        for s in seeds
    ]

    def assign() -> int:
        moved = 0
        for ci in clusters:
            ci.members = []
        for idx, it in enumerate(items):
            best_c = -1
            best_s = -1.0
            for ci, cl in enumerate(clusters):
                s = cosine(it.tf, it.norm, cl.centroid, cl.centroid_norm)
                if s > best_s:
                    best_s = s
                    best_c = ci
            if best_s < sim_threshold:
                continue
            clusters[best_c].members.append(idx)
            moved += 1
        return moved

    def recompute() -> None:
        for cl in clusters:
            if not cl.members:
                continue
            agg: dict[str, float] = defaultdict(float)
            for m in cl.members:
                for tok, w in items[m].tf.items():
                    agg[tok] += w
            sz = len(cl.members)
            agg2 = {t: w / sz for t, w in agg.items()}
            cl.centroid = agg2
            cl.centroid_norm = math.sqrt(sum(w * w for w in agg2.values()))

    for _ in range(3):
        assign()
        recompute()
    assign()

    return clusters


def detect_size_elbow(sizes_desc: list[int], min_keep: int = 2) -> tuple[int, list[float]]:
    """Find the elbow in a size-descending list using the
    "max distance from chord" method (kneedle-style, simplified).

    Given sizes sorted descending, draw a chord from (0, sizes[0]) to
    (n-1, sizes[-1]); the elbow is the point with maximum perpendicular
    distance to that chord. Returns (elbow_index, distances).

    The elbow index is the LAST cluster to keep (0-indexed inclusive),
    so recommended_k = elbow_index + 1.

    `min_keep` ensures we always recommend at least k=2 (otherwise
    elbow detection on near-uniform distributions returns 1).
    """
    n = len(sizes_desc)
    if n <= min_keep:
        return n - 1 if n > 0 else 0, []

    x0, y0 = 0.0, float(sizes_desc[0])
    x1, y1 = float(n - 1), float(sizes_desc[-1])
    dx, dy = x1 - x0, y1 - y0
    chord_len = math.sqrt(dx * dx + dy * dy)
    if chord_len == 0:
        return min_keep - 1, []

    distances: list[float] = []
    for i, s in enumerate(sizes_desc):
        x, y = float(i), float(s)
        num = abs(dy * (x - x0) - dx * (y - y0))
        distances.append(num / chord_len)

    elbow = max(range(n), key=lambda i: distances[i])
    if elbow + 1 < min_keep:
        elbow = min_keep - 1
    return elbow, distances


def render_size_histogram(sizes_desc: list[int], width: int = 40) -> str:
    """ASCII bar chart of cluster sizes (one row per cluster, descending)."""
    if not sizes_desc:
        return "(no clusters)"
    max_s = sizes_desc[0]
    if max_s == 0:
        return "(all clusters empty)"
    lines: list[str] = []
    for i, s in enumerate(sizes_desc):
        bar_len = max(1, int(width * s / max_s))
        lines.append(f"  cluster {i:2d}  {'█' * bar_len} {s}")
    return "\n".join(lines)


def cluster_top_tokens(
    cluster: Cluster, items: list[Item], idf: dict[str, float], top_n: int
) -> list[tuple[str, float]]:
    if not cluster.members:
        return []
    agg: Counter = Counter()
    for m in cluster.members:
        for tok in items[m].tokens:
            agg[tok] += 1
    sz = len(cluster.members)
    scored: list[tuple[str, float]] = []
    for tok, c in agg.items():
        if c < 2:
            continue
        score = (c / sz) * idf.get(tok, 0.0)
        scored.append((tok, score))
    scored.sort(key=lambda x: -x[1])
    return scored[:top_n]


def cluster_exemplars(cluster: Cluster, items: list[Item], top_n: int) -> list[Item]:
    if not cluster.members:
        return []
    scored = []
    for m in cluster.members:
        s = cosine(
            items[m].tf, items[m].norm, cluster.centroid, cluster.centroid_norm
        )
        scored.append((s, m))
    scored.sort(reverse=True)
    return [items[idx] for _, idx in scored[:top_n]]


MILLER_UPPER = 9  # 7 + 2: cognitive ceiling for principle count


def write_outputs(
    clusters: list[Cluster],
    items: list[Item],
    idf: dict[str, float],
    run_dir: Path,
    top_tokens: int,
    min_cluster: int,
    auto_k_recommended: int | None,
) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)

    sized = [
        (i, c) for i, c in enumerate(clusters) if len(c.members) >= min_cluster
    ]
    sized.sort(key=lambda kv: -len(kv[1].members))

    sizes_desc = [len(c.members) for _, c in sized]
    elbow_idx, elbow_distances = detect_size_elbow(sizes_desc)
    recommended_k_from_elbow = elbow_idx + 1 if sized else 0
    miller_capped_k = (
        min(recommended_k_from_elbow, MILLER_UPPER) if sized else 0
    )

    payload = {
        "n_items": len(items),
        "k_input": len(clusters),
        "k_kept": len(sized),
        "min_cluster": min_cluster,
        "auto_k_pre_filter": auto_k_recommended,
        "size_elbow": {
            "elbow_index_0based": elbow_idx,
            "recommended_k_from_elbow": recommended_k_from_elbow,
            "miller_capped_k": miller_capped_k,
            "miller_upper": MILLER_UPPER,
            "elbow_distances": [round(d, 3) for d in elbow_distances],
        },
        "size_histogram": [{"cluster_id": i, "size": s} for i, s in enumerate(sizes_desc)],
        "clusters": [],
    }

    md_lines: list[str] = []
    md_lines.append("# Induced principle candidates\n")
    md_lines.append(
        "Generated by `bootstrap/scripts/induce_principles.py`. "
        "Each cluster is a candidate principle that **emerged from data**, "
        "not from prior knowledge. Read top-tokens + exemplars and write a "
        "name + criterion for each. Mark `source: data-induced` when "
        "promoting to `eval-design.md > principles[]`.\n"
    )
    md_lines.append(f"**Corpus**: {len(items)} items, kept {len(sized)} clusters of size ≥ {min_cluster}.\n")

    md_lines.append("\n## Cluster size distribution\n")
    md_lines.append("Sizes (descending). Use this to pick how many clusters to promote — **don't trust the k=N default; trust the elbow**.\n")
    md_lines.append("```")
    md_lines.append(render_size_histogram(sizes_desc))
    md_lines.append("```\n")
    if sized:
        md_lines.append(f"**Size elbow detected at cluster {elbow_idx} (0-based)**, suggesting recommended_k = {recommended_k_from_elbow}.")
        if recommended_k_from_elbow > MILLER_UPPER:
            md_lines.append(
                f"\n> **Cognitive ceiling warning**: elbow suggests {recommended_k_from_elbow} clusters, "
                f"but Miller 7±2 + standard inter-rater reliability practice caps "
                f"workable principle count at ~{MILLER_UPPER}. **Recommended_k after Miller cap: {miller_capped_k}**. "
                "If you need more axes, split this evaluation into multiple sub-evaluations rather than one with N>9 principles."
            )
        elif recommended_k_from_elbow < 3:
            md_lines.append(
                f"\n> **Few-cluster warning**: elbow suggests only {recommended_k_from_elbow} clusters. "
                "Either the corpus is too homogeneous (most items map to 1-2 themes) or min-cluster is too high. "
                "Consider lowering `--min-cluster` and re-running, or accepting that this corpus has only 1-2 emergent principles."
            )
        else:
            md_lines.append(f"\n> Elbow + Miller cap agree: keep top **{miller_capped_k}** clusters as data-induced candidates.")

    for new_id, (orig_id, cl) in enumerate(sized):
        toks = cluster_top_tokens(cl, items, idf, top_tokens)
        exes = cluster_exemplars(cl, items, 3)
        cluster_dict = {
            "cluster_id": new_id,
            "original_seed_id": orig_id,
            "size": len(cl.members),
            "size_pct_of_corpus": round(len(cl.members) / max(1, len(items)), 3),
            "top_tokens": [{"token": t, "score": round(s, 3)} for t, s in toks],
            "exemplar_items": [
                {"source_id": e.source_id, "text": e.text} for e in exes
            ],
            "all_member_source_ids": [items[m].source_id for m in cl.members],
        }
        payload["clusters"].append(cluster_dict)

        md_lines.append(f"\n## Cluster {new_id}  (size = {len(cl.members)}, {cluster_dict['size_pct_of_corpus']*100:.1f}% of corpus)")
        md_lines.append("**Top tokens**:")
        if toks:
            md_lines.append("- " + ", ".join(f"`{t}` ({s:.2f})" for t, s in toks))
        md_lines.append("\n**Exemplars** (closest to centroid):")
        for e in exes:
            md_lines.append(f"- [{e.source_id}] {e.text[:300]}")
        md_lines.append("\n**Suggested principle name**: _<TODO: name this cluster>_")
        md_lines.append("**Suggested criterion**: _<TODO: write 1-line criterion based on top tokens>_")

    md_lines.append("\n---\n")
    md_lines.append("## Hybrid mode: cross-validation against hypothesis principles\n")
    md_lines.append(
        "If you arrived here from `bootstrap` Step 2c (hybrid mode), "
        "compare each cluster above to your hypothesis principles:\n"
    )
    md_lines.append("- **cluster has corresponding hypothesis** → mark hypothesis as `hybrid-promoted` (cross-validated, highest confidence)")
    md_lines.append("- **cluster has no corresponding hypothesis** → flag as `data-induced` candidate, present in Step 3 confirmation for user to decide")
    md_lines.append("- **hypothesis has no corresponding cluster** → keep as `hypothesis-validated` if data row coverage ≥ 30%, else recommend dropping\n")

    (run_dir / "clusters.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    (run_dir / "cluster-summary.md").write_text("\n".join(md_lines))

    return {
        "n_items": len(items),
        "k_kept": len(sized),
        "cluster_sizes": [len(c.members) for _, c in sized],
        "size_elbow_recommended_k": recommended_k_from_elbow,
        "miller_capped_k": miller_capped_k,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--corpus", type=Path, required=True)
    p.add_argument(
        "--field",
        type=str,
        default=None,
        help="若 corpus 是 JSONL，从这个字段取文本（list[str] 会展开）",
    )
    p.add_argument(
        "--k",
        type=str,
        default="auto",
        help="簇数；'auto' 跑 k_max 后由 size elbow 推荐保留几条（默认 auto）。手动覆盖给整数",
    )
    p.add_argument(
        "--k-max",
        type=int,
        default=15,
        help="auto 模式下先聚成几个候选簇供 elbow 检测（默认 15；不应低于 Miller 上限 9）",
    )
    p.add_argument("--top-tokens", type=int, default=12)
    p.add_argument(
        "--min-cluster",
        type=str,
        default="auto",
        help="过滤掉 size 小于此值的簇（噪声）；'auto' 用 corpus_size × --min-cluster-pct，下限 10",
    )
    p.add_argument(
        "--min-cluster-pct",
        type=float,
        default=0.01,
        help="auto 模式下 min_cluster 占 corpus 的比例（默认 1%%）",
    )
    p.add_argument(
        "--run-dir", type=Path, required=True, help="输出 clusters.json + cluster-summary.md"
    )
    p.add_argument("--quiet", action="store_true")
    args = p.parse_args()

    if not args.corpus.exists():
        print(f"corpus not found: {args.corpus}", file=sys.stderr)
        return 2

    items = load_corpus(args.corpus, args.field)
    if not items:
        print("empty corpus after parsing", file=sys.stderr)
        return 2

    if args.k == "auto":
        k_to_use = args.k_max
        auto_k = True
    else:
        try:
            k_to_use = int(args.k)
        except ValueError:
            print(f"--k must be 'auto' or an int, got {args.k!r}", file=sys.stderr)
            return 2
        auto_k = False

    if args.min_cluster == "auto":
        min_cluster = max(10, int(len(items) * args.min_cluster_pct))
    else:
        try:
            min_cluster = int(args.min_cluster)
        except ValueError:
            print(f"--min-cluster must be 'auto' or an int, got {args.min_cluster!r}", file=sys.stderr)
            return 2

    if not args.quiet:
        print(f"loaded {len(items)} items from {args.corpus}", file=sys.stderr)
        print(
            f"k = {k_to_use} ({'auto via elbow on k_max=' + str(args.k_max) if auto_k else 'manual override'}), "
            f"min_cluster = {min_cluster} "
            f"({'auto = corpus × ' + str(args.min_cluster_pct) if args.min_cluster == 'auto' else 'manual override'})",
            file=sys.stderr,
        )

    idf, _ = compute_tfidf(items)
    clusters = induce(items, k=k_to_use)
    summary = write_outputs(
        clusters,
        items,
        idf,
        args.run_dir,
        args.top_tokens,
        min_cluster,
        auto_k_recommended=k_to_use if auto_k else None,
    )

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
