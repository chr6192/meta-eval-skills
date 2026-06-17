#!/usr/bin/env python3
"""
unwrap_markdown.py —— 把 markdown 段落里被硬折行（hard-wrap）的 prose
合并回单行，方便编辑和 diff。

只动「段落体 / 列表项延续行 / 引用块体」；下面这些块**原样保留**：
- fenced code (``` 或 ~~~)
- 缩进代码（行首 ≥4 空格）
- 表格行（含 |）
- 标题（# 开头 或 setext === / ---）
- HR / front-matter 分隔（--- *** ___）
- HTML 块（行首 < 开头）
- 空行（保留段落边界）

CJK 拼接规则：合并两行时，若接缝任一侧为 CJK / 全角，则不加空格；
否则加单个空格（保留英文词间空格）。

用法：
    # 1. 看哪些文件会被改、改多少处（默认）
    python3 scripts/unwrap_markdown.py 'skills/**/*.md' 'docs/**/*.md' README.md

    # 2. 看 diff 预览（不写盘）
    python3 scripts/unwrap_markdown.py --diff workspace/dist/v0-uncalibrated-bundle/README.md

    # 3. 真改（覆盖原文件）
    python3 scripts/unwrap_markdown.py --write 'skills/**/*.md' 'docs/**/*.md'

    # 4. CI 模式：只要还有可合并段落就退出码 1
    python3 scripts/unwrap_markdown.py --check '**/*.md'
"""

from __future__ import annotations

import argparse
import difflib
import glob
import re
import sys
import unicodedata
from pathlib import Path

# ---------------------------------------------------------------------------
# 行分类
# ---------------------------------------------------------------------------

RE_FENCE = re.compile(r"^\s{0,3}(```+|~~~+)")
RE_HEADING_ATX = re.compile(r"^\s{0,3}#{1,6}(\s|$)")
RE_HR = re.compile(r"^\s{0,3}([-*_])\s*(\1\s*){2,}$")
RE_FRONT_MATTER = re.compile(r"^---\s*$")
RE_LIST_ITEM = re.compile(r"^(\s*)([-*+]|\d+\.)\s+")
RE_BLOCKQUOTE = re.compile(r"^(\s*)(>+)\s?")
RE_HTML_BLOCK = re.compile(r"^\s{0,3}<")
RE_INDENT_CODE = re.compile(r"^( {4,}|\t)")
RE_TABLE = re.compile(r"^\s*\|.*\|\s*$")
RE_SETEXT_UNDER = re.compile(r"^\s{0,3}(=+|-+)\s*$")


def is_blank(line: str) -> bool:
    return line.strip() == ""


def is_table(line: str) -> bool:
    s = line.strip()
    if "|" not in s:
        return False
    # 至少两个 | 才算表格行（避免误伤行内一个 |）
    return s.count("|") >= 2 and (s.startswith("|") or s.endswith("|") or "---" in s)


def is_block_boundary(line: str) -> bool:
    """这一行本身就是新块的开头 → 段落必须在它之前断开。"""
    if is_blank(line):
        return True
    if RE_FENCE.match(line):
        return True
    if RE_HEADING_ATX.match(line):
        return True
    if RE_HR.match(line):
        return True
    if RE_LIST_ITEM.match(line):
        return True
    if RE_BLOCKQUOTE.match(line):
        return True
    if RE_HTML_BLOCK.match(line):
        return True
    if RE_INDENT_CODE.match(line):
        return True
    if is_table(line):
        return True
    return False


# ---------------------------------------------------------------------------
# CJK-aware 行拼接
# ---------------------------------------------------------------------------

def _is_wide(ch: str) -> bool:
    if not ch:
        return False
    return unicodedata.east_asian_width(ch) in ("W", "F")


def _is_cjk_letter(ch: str) -> bool:
    """汉字 / 假名 / 谚文（**不含** CJK 标点，标点已自带视觉间距）。"""
    if not ch:
        return False
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF       # CJK Unified
        or 0x3400 <= cp <= 0x4DBF    # ext A
        or 0x20000 <= cp <= 0x2A6DF  # ext B
        or 0x3040 <= cp <= 0x309F    # 平假名
        or 0x30A0 <= cp <= 0x30FF    # 片假名
        or 0xAC00 <= cp <= 0xD7AF    # 谚文
    )


# ASCII 一侧需要"盘古之白"的字符集：**仅字母与数字**。
# 所有 ASCII 标点都不触发盘古之白：
# - `*` `_` `` ` `` `\` —— markdown 语法字符（emphasis / code），紧贴是必须的
# - `[` `]` `(` `)` —— 链接 `[text](url)` 与中文括号 `(全量)` 都依赖紧贴
# - `.` `,` `;` `:` `!` `?` `/` —— 句末/路径/版本号 `v0.7`，紧贴更稳
# - `{` `}` —— 模板/JSON 标记，少见但不动
# 这种保守口径只修真正常见的需求：CJK 字 ↔ ASCII 单词/数字（如 `每个 skill`、`36 个`）
_PANGU_ASCII = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def pangu_join(left: str, right: str) -> str:
    """在 left 末尾和 right 开头之间，按盘古之白规则插入空格（如有必要）。"""
    if not left or not right:
        return left + right
    last = left[-1]
    first = right[0]
    if last in " \t" or first in " \t":
        return left + right
    if _is_cjk_letter(last) and first in _PANGU_ASCII:
        return left + " " + right
    if _is_cjk_letter(first) and last in _PANGU_ASCII:
        return left + " " + right
    return left + right


def join_inline(prev: str, nxt: str) -> str:
    """合并两行：CJK↔CJK 紧贴；CJK↔ASCII 加空格（盘古之白）；ASCII↔ASCII 加空格。"""
    prev_r = prev.rstrip()
    nxt_l = nxt.lstrip()
    if not prev_r:
        return nxt_l
    if not nxt_l:
        return prev_r
    last = prev_r[-1]
    first = nxt_l[0]
    if last in " \t":
        return prev_r + nxt_l
    # 双 CJK 直接拼（含 CJK 标点）
    if _is_wide(last) and _is_wide(first):
        return prev_r + nxt_l
    # CJK 字 ↔ ASCII 字符 → 盘古之白
    if (_is_cjk_letter(last) and first in _PANGU_ASCII) or (
        _is_cjk_letter(first) and last in _PANGU_ASCII
    ):
        return prev_r + " " + nxt_l
    # 其余 wide ↔ ASCII 标点 / wide 标点 ↔ ASCII：紧贴
    if _is_wide(last) or _is_wide(first):
        return prev_r + nxt_l
    # 双 ASCII：加单空格
    return prev_r + " " + nxt_l


# ---------------------------------------------------------------------------
# 行内盘古之白（仅修接缝，不动其它）
# ---------------------------------------------------------------------------

def pangu_line(line: str) -> tuple[str, int]:
    """对单行做盘古之白。返回 (新行, 插入的空格数)。
    保护行内 code（反引号包裹的部分）不被改。
    """
    parts = re.split(r"(`[^`\n]*`)", line)
    inserts = 0
    for i, seg in enumerate(parts):
        if i % 2 == 1:
            continue  # 行内 code 不动
        out = []
        prev_ch = ""
        for ch in seg:
            if prev_ch:
                if (_is_cjk_letter(prev_ch) and ch in _PANGU_ASCII) or (
                    _is_cjk_letter(ch) and prev_ch in _PANGU_ASCII
                ):
                    out.append(" ")
                    inserts += 1
            out.append(ch)
            prev_ch = ch
        parts[i] = "".join(out)
    return "".join(parts), inserts


# ---------------------------------------------------------------------------
# 主转换
# ---------------------------------------------------------------------------

def unwrap(text: str) -> tuple[str, int]:
    """返回 (新文本, 合并次数)。"""
    lines = text.splitlines(keepends=False)
    out: list[str] = []
    i = 0
    in_fence = False
    fence_marker = ""
    in_front_matter = False
    merges = 0

    n = len(lines)
    while i < n:
        line = lines[i]

        # ---- front-matter ----
        if i == 0 and RE_FRONT_MATTER.match(line):
            in_front_matter = True
            out.append(line)
            i += 1
            continue
        if in_front_matter:
            out.append(line)
            if RE_FRONT_MATTER.match(line):
                in_front_matter = False
            i += 1
            continue

        # ---- fenced code ----
        if not in_fence:
            m = RE_FENCE.match(line)
            if m:
                in_fence = True
                fence_marker = m.group(1)[0]  # ` 或 ~
                out.append(line)
                i += 1
                continue
        else:
            out.append(line)
            m = RE_FENCE.match(line)
            if m and m.group(1)[0] == fence_marker:
                in_fence = False
            i += 1
            continue

        # ---- 直接保留的行 ----
        if (
            is_blank(line)
            or RE_HEADING_ATX.match(line)
            or RE_HR.match(line)
            or RE_HTML_BLOCK.match(line)
            or RE_INDENT_CODE.match(line)
            or is_table(line)
        ):
            out.append(line)
            i += 1
            continue

        # ---- 列表项：合并它的延续行 ----
        m_list = RE_LIST_ITEM.match(line)
        if m_list:
            cur = line
            i += 1
            while i < n:
                nxt = lines[i]
                if is_blank(nxt):
                    break
                if is_block_boundary(nxt):
                    # 新列表项 / 表格 / 代码 / 标题 / 引用 / HTML —— 必须断开
                    break
                # setext 下划线
                if RE_SETEXT_UNDER.match(nxt) and cur.strip():
                    break
                cur = join_inline(cur, nxt)
                merges += 1
                i += 1
            out.append(cur)
            continue

        # ---- 引用块：按嵌套层级合并 ----
        m_bq = RE_BLOCKQUOTE.match(line)
        if m_bq:
            indent = m_bq.group(1)
            level = len(m_bq.group(2))  # > 的层数
            prefix = f"{indent}{'>' * level} "
            content = line[m_bq.end():]
            cur = content
            i += 1
            while i < n:
                nxt = lines[i]
                if is_blank(nxt):
                    break
                m2 = RE_BLOCKQUOTE.match(nxt)
                if not m2 or len(m2.group(2)) != level:
                    break
                payload = nxt[m2.end():]
                # 如果引用块内嵌了列表/标题/代码，就不再合并
                if (
                    RE_LIST_ITEM.match(payload)
                    or RE_HEADING_ATX.match(payload)
                    or RE_FENCE.match(payload)
                    or is_table(payload)
                ):
                    break
                cur = join_inline(cur, payload)
                merges += 1
                i += 1
            out.append(prefix + cur)
            continue

        # ---- 普通段落：合并到下一个块边界 ----
        cur = line
        i += 1
        while i < n:
            nxt = lines[i]
            if is_blank(nxt):
                break
            if is_block_boundary(nxt):
                break
            if RE_SETEXT_UNDER.match(nxt):
                break
            cur = join_inline(cur, nxt)
            merges += 1
            i += 1
        out.append(cur)

    new_text = "\n".join(out)
    if text.endswith("\n") and not new_text.endswith("\n"):
        new_text += "\n"
    return new_text, merges


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def expand(patterns: list[str]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for pat in patterns:
        # 让 ** 自动递归
        for p in glob.glob(pat, recursive=True):
            path = Path(p)
            if path.is_file() and path.suffix.lower() in {".md", ".markdown"}:
                if path not in seen:
                    seen.add(path)
                    out.append(path)
    return sorted(out)


def pangu_pass(text: str) -> tuple[str, int]:
    """对整篇 markdown 做盘古之白：保护代码块、表格、缩进代码、HTML 块、front-matter。"""
    lines = text.splitlines(keepends=False)
    in_fence = False
    fence_marker = ""
    in_front_matter = False
    out = []
    inserts = 0
    for i, line in enumerate(lines):
        if i == 0 and RE_FRONT_MATTER.match(line):
            in_front_matter = True
            out.append(line)
            continue
        if in_front_matter:
            out.append(line)
            if RE_FRONT_MATTER.match(line):
                in_front_matter = False
            continue
        if not in_fence:
            m = RE_FENCE.match(line)
            if m:
                in_fence = True
                fence_marker = m.group(1)[0]
                out.append(line)
                continue
        else:
            out.append(line)
            m = RE_FENCE.match(line)
            if m and m.group(1)[0] == fence_marker:
                in_fence = False
            continue
        if RE_INDENT_CODE.match(line) or is_table(line) or RE_HTML_BLOCK.match(line):
            out.append(line)
            continue
        new_line, n = pangu_line(line)
        inserts += n
        out.append(new_line)
    new_text = "\n".join(out)
    if text.endswith("\n") and not new_text.endswith("\n"):
        new_text += "\n"
    return new_text, inserts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="文件或 glob，如 'skills/**/*.md'")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="覆盖原文件")
    mode.add_argument("--diff", action="store_true", help="打印 unified diff")
    mode.add_argument("--check", action="store_true", help="CI 模式：有可合并段落则退出码 1")
    ap.add_argument("--pangu-only", action="store_true",
                    help="不合并段落，只做行内盘古之白（CJK↔ASCII 加空格）")
    ap.add_argument("--no-pangu", action="store_true",
                    help="unwrap 时禁用合并接缝处的盘古之白逻辑（仅作为退出闸）")
    args = ap.parse_args()

    files = expand(args.paths)
    if not files:
        print("没匹配到任何 .md 文件", file=sys.stderr)
        return 2

    total_changes = 0
    changed_files = 0
    metric = "inserts" if args.pangu_only else "merges"

    for fp in files:
        original = fp.read_text(encoding="utf-8")
        if args.pangu_only:
            new, n = pangu_pass(original)
        else:
            new, n = unwrap(original)
            if not args.no_pangu:
                # unwrap 已用 join_inline 处理了接缝；这里再做一遍行内 pangu，
                # 顺手把原文中段落内已存在的紧贴接缝也修了（更彻底）
                new, extra = pangu_pass(new)
                n += extra
        if new == original:
            continue
        changed_files += 1
        total_changes += n

        if args.diff:
            for ln in difflib.unified_diff(
                original.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=str(fp),
                tofile=str(fp) + " (fixed)",
            ):
                sys.stdout.write(ln)
        elif args.write:
            fp.write_text(new, encoding="utf-8")
            print(f"[write] {fp}  {metric}={n}")
        else:
            print(f"[dry]   {fp}  {metric}={n}")

    summary = f"\n汇总：{changed_files} 个文件待改 / {total_changes} 处 {metric}"
    print(summary, file=sys.stderr)

    if args.check and changed_files > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
