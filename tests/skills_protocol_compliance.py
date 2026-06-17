"""Static lint: enforce the Anthropic Skills protocol on skills/

This script validates that every skill under skills/ obeys the Anthropic
Agent Skills protocol so the repo stays installable as a plugin / skill
collection across iterations.

Run as:

    python3 tests/skills_protocol_compliance.py

Exit code:
    0  = clean (zero violations)
    1  = violations found
    2  = script error

Hard rules enforced (each = independent check):

  R1  every direct child of skills/ is a directory
  R2  every skill directory contains a SKILL.md (exact case)
  R3  SKILL.md begins with a YAML frontmatter delimited by '---'
  R4  frontmatter has a non-empty `name`
  R5  `name` is kebab-case: ^[a-z0-9]+(-[a-z0-9]+)*$, max 64 chars
  R6  `name` equals the parent directory name
  R7  frontmatter has a non-empty `description`, ≤ 1024 chars
  R8  skill `name`s are unique across the repo
  R9  body length ≤ 500 lines (warning, but treated as violation)
  R10 no Windows-style backslash paths in SKILL.md (e.g. scripts\\foo.py)
  R11 every relative file reference in SKILL.md actually exists
  R12 `.claude-plugin/plugin.json` (if present) is valid JSON with `name`
      and `version`

Philosophy:

This is the **inverse projection** of the Anthropic Agent Skills protocol.
The protocol says "every skill must …"; this lint flags every place where
the repo silently drifts from that. It is intentionally conservative — it
does not enforce the soft / stylistic rules (e.g. "third-person
description", "include WHEN trigger phrasing"), only the rules that, if
broken, would make the skill non-installable or ambiguous to the agent
runtime.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / "skills"
PLUGIN_MANIFEST = REPO_ROOT / ".claude-plugin" / "plugin.json"

# ---------------------------------------------------------------------------
# Anthropic Agent Skills protocol constants
# (source: Anthropic Skills authoring guide; mirrored in
# ~/.cursor/skills-cursor/create-skill/SKILL.md)
# ---------------------------------------------------------------------------
NAME_MAX_LEN = 64
DESC_MAX_LEN = 1024
BODY_MAX_LINES = 500  # source: Anthropic guide §"Keep SKILL.md Under 500 Lines"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# Skip directories that aren't skill directories (e.g. hidden, dotfiles)
SKILL_DIR_SKIP_PREFIXES = (".", "_")


@dataclass
class Violation:
    rule: str  # e.g. "R5"
    file: Path | None
    line_no: int | None
    message: str
    fix: str = ""


@dataclass
class SkillReport:
    path: Path
    name: str | None = None
    description: str | None = None
    body_lines: int = 0
    violations: list[Violation] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Minimal YAML frontmatter parser (stdlib-only)
#
# Handles the subset that Anthropic Skills frontmatter actually uses:
#   key: value
#   key: "value"
#   key: 'value'
#   key: >       (folded scalar — newlines collapsed to spaces)
#     line 1
#     line 2
#   key: |       (literal scalar — newlines preserved)
#     line 1
#     line 2
#
# Does NOT support flow-style mappings, anchors, tags, or nested objects —
# Skills frontmatter is flat by convention.
# ---------------------------------------------------------------------------
def parse_frontmatter(text: str) -> tuple[dict[str, str], int, str | None]:
    """Return (mapping, body_start_line_idx, error_message_or_None).

    body_start_line_idx is 0-based index of the first body line after the
    closing '---'. If no frontmatter found, returns ({}, 0, error).
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, 0, "missing opening '---' frontmatter delimiter"

    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, 0, "missing closing '---' frontmatter delimiter"

    mapping: dict[str, str] = {}
    i = 1
    while i < end:
        raw = lines[i]
        if not raw.strip() or raw.lstrip().startswith("#"):
            i += 1
            continue
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", raw)
        if not m:
            i += 1
            continue
        key, val = m.group(1), m.group(2).strip()
        if val in (">", "|", ">-", "|-"):
            folded = val.startswith(">")
            collected: list[str] = []
            i += 1
            block_indent = None
            while i < end:
                nxt = lines[i]
                if not nxt.strip():
                    collected.append("")
                    i += 1
                    continue
                stripped_indent = len(nxt) - len(nxt.lstrip())
                if block_indent is None:
                    block_indent = stripped_indent
                if stripped_indent < block_indent:
                    break
                collected.append(nxt[block_indent:])
                i += 1
            if folded:
                joined = " ".join(line.strip() for line in collected if line.strip())
                mapping[key] = joined
            else:
                mapping[key] = "\n".join(collected).rstrip()
            continue
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]
        mapping[key] = val
        i += 1

    return mapping, end + 1, None


# ---------------------------------------------------------------------------
# Per-skill checks
# ---------------------------------------------------------------------------
def check_skill_dir(skill_dir: Path) -> SkillReport:
    rep = SkillReport(path=skill_dir)
    skill_md = skill_dir / "SKILL.md"

    # R2
    if not skill_md.is_file():
        rep.violations.append(
            Violation(
                rule="R2",
                file=skill_dir,
                line_no=None,
                message=f"missing SKILL.md in skill directory {skill_dir.name}/",
                fix="create skills/{name}/SKILL.md with frontmatter (name + description)",
            )
        )
        return rep

    # R3..R11 require we read the file
    text = skill_md.read_text(errors="replace")
    fm, body_start, fm_err = parse_frontmatter(text)

    # R3
    if fm_err is not None:
        rep.violations.append(
            Violation(
                rule="R3",
                file=skill_md,
                line_no=1,
                message=fm_err,
                fix="wrap metadata in '---\\n...\\n---' at the top of SKILL.md",
            )
        )
        # Still try to lint the body even if frontmatter is malformed.

    name = fm.get("name", "").strip()
    desc = fm.get("description", "").strip()
    rep.name = name or None
    rep.description = desc or None

    # R4 / R5 / R6
    if not name:
        rep.violations.append(
            Violation(
                rule="R4",
                file=skill_md,
                line_no=1,
                message="frontmatter missing 'name' (or empty)",
                fix=f"add 'name: {skill_dir.name}' to frontmatter",
            )
        )
    else:
        if len(name) > NAME_MAX_LEN:
            rep.violations.append(
                Violation(
                    rule="R5",
                    file=skill_md,
                    line_no=1,
                    message=f"name length {len(name)} exceeds {NAME_MAX_LEN}",
                    fix="shorten the skill name",
                )
            )
        if not NAME_RE.match(name):
            rep.violations.append(
                Violation(
                    rule="R5",
                    file=skill_md,
                    line_no=1,
                    message=(
                        f"name '{name}' is not kebab-case "
                        f"(allowed: lowercase letters, digits, hyphens; "
                        f"no leading/trailing/double hyphens)"
                    ),
                    fix="rename to lowercase-kebab-case",
                )
            )
        if name != skill_dir.name:
            rep.violations.append(
                Violation(
                    rule="R6",
                    file=skill_md,
                    line_no=1,
                    message=(
                        f"frontmatter name '{name}' != directory name "
                        f"'{skill_dir.name}'"
                    ),
                    fix=(
                        f"either rename the directory to '{name}' or "
                        f"change frontmatter name to '{skill_dir.name}'"
                    ),
                )
            )

    # R7
    if not desc:
        rep.violations.append(
            Violation(
                rule="R7",
                file=skill_md,
                line_no=1,
                message="frontmatter missing 'description' (or empty)",
                fix="add a non-empty description (≤ 1024 chars) telling the agent WHAT and WHEN",
            )
        )
    elif len(desc) > DESC_MAX_LEN:
        rep.violations.append(
            Violation(
                rule="R7",
                file=skill_md,
                line_no=1,
                message=(
                    f"description length {len(desc)} exceeds {DESC_MAX_LEN}"
                ),
                fix="shorten description; move detail into the body or reference files",
            )
        )

    # R9 — body line count
    body_text = "\n".join(text.splitlines()[body_start:])
    body_lines = body_text.count("\n") + (1 if body_text and not body_text.endswith("\n") else 0)
    rep.body_lines = body_lines
    if body_lines > BODY_MAX_LINES:
        rep.violations.append(
            Violation(
                rule="R9",
                file=skill_md,
                line_no=body_start + 1,
                message=(
                    f"SKILL.md body is {body_lines} lines "
                    f"(> {BODY_MAX_LINES})"
                ),
                fix=(
                    "split detail into reference.md / examples.md / "
                    "scripts/ and link from SKILL.md (progressive disclosure)"
                ),
            )
        )

    # R10 — Windows-style paths
    for line_no, line in enumerate(text.splitlines(), start=1):
        # match e.g. scripts\foo.py or assets\bar.md (but skip code fences
        # implementing escape sequences)
        for m in re.finditer(r"\b([\w.-]+\\[\w./-]+)", line):
            token = m.group(1)
            # Allow `\n`, `\t` etc inside back-tick strings — only flag
            # path-like tokens with file extension or directory segment.
            if "/" in token or "." in token.split("\\")[-1]:
                rep.violations.append(
                    Violation(
                        rule="R10",
                        file=skill_md,
                        line_no=line_no,
                        message=f"Windows-style path '{token}' (use forward slashes)",
                        fix=token.replace("\\", "/"),
                    )
                )

    # R11 — relative file references exist
    # Match markdown links [text](path) and bare `path` references that look
    # like file paths inside backticks. Only check non-URL relative paths.
    body_only = "\n".join(text.splitlines()[body_start:])
    seen_refs: set[str] = set()

    def _check_ref(ref: str, line_no: int) -> None:
        if ref in seen_refs:
            return
        seen_refs.add(ref)
        if ref.startswith(("http://", "https://", "mailto:", "#")):
            return
        # strip query/fragment
        clean = ref.split("#", 1)[0].split("?", 1)[0]
        if not clean:
            return
        # only flag refs that look like a real file (have an extension or /)
        if "/" not in clean and "." not in clean:
            return
        target = (skill_dir / clean).resolve()
        if target.exists():
            return
        # also try resolving relative to repo root for ./ or absolute-style
        alt = (REPO_ROOT / clean.lstrip("./")).resolve()
        if alt.exists():
            return
        rep.violations.append(
            Violation(
                rule="R11",
                file=skill_md,
                line_no=line_no,
                message=f"reference '{ref}' does not exist",
                fix=(
                    "fix the path or remove the reference; "
                    "Anthropic protocol requires references to be one level "
                    "deep and resolvable from the skill directory"
                ),
            )
        )

    for line_no, line in enumerate(body_only.splitlines(), start=body_start + 1):
        for m in re.finditer(r"\[[^\]]+\]\(([^)]+)\)", line):
            _check_ref(m.group(1).strip(), line_no)

    return rep


# ---------------------------------------------------------------------------
# Repo-level checks
# ---------------------------------------------------------------------------
def collect_skill_dirs() -> list[Path]:
    if not SKILLS_DIR.is_dir():
        return []
    out: list[Path] = []
    for entry in sorted(SKILLS_DIR.iterdir()):
        if entry.name.startswith(SKILL_DIR_SKIP_PREFIXES):
            continue
        out.append(entry)
    return out


def check_skills_root(entries: list[Path]) -> list[Violation]:
    """R1: every direct child of skills/ is a directory."""
    out: list[Violation] = []
    for e in entries:
        if not e.is_dir():
            out.append(
                Violation(
                    rule="R1",
                    file=e,
                    line_no=None,
                    message=(
                        f"unexpected non-directory entry under skills/: "
                        f"{e.name}"
                    ),
                    fix=(
                        "skills/ must contain only skill directories; "
                        "move or delete this file"
                    ),
                )
            )
    return out


def check_unique_names(reports: list[SkillReport]) -> list[Violation]:
    """R8: skill `name` is unique across the repo."""
    out: list[Violation] = []
    by_name: dict[str, list[SkillReport]] = {}
    for r in reports:
        if r.name:
            by_name.setdefault(r.name, []).append(r)
    for name, group in by_name.items():
        if len(group) > 1:
            paths = ", ".join(str(g.path.relative_to(REPO_ROOT)) for g in group)
            for r in group:
                out.append(
                    Violation(
                        rule="R8",
                        file=r.path / "SKILL.md",
                        line_no=1,
                        message=(
                            f"duplicate skill name '{name}' across: {paths}"
                        ),
                        fix="rename one of the skills to make name globally unique",
                    )
                )
    return out


def check_plugin_manifest() -> list[Violation]:
    """R12: .claude-plugin/plugin.json (if present) is well-formed."""
    out: list[Violation] = []
    if not PLUGIN_MANIFEST.is_file():
        return out
    try:
        data = json.loads(PLUGIN_MANIFEST.read_text())
    except json.JSONDecodeError as exc:
        out.append(
            Violation(
                rule="R12",
                file=PLUGIN_MANIFEST,
                line_no=getattr(exc, "lineno", None),
                message=f"invalid JSON: {exc.msg}",
                fix="fix JSON syntax",
            )
        )
        return out
    if not isinstance(data, dict):
        out.append(
            Violation(
                rule="R12",
                file=PLUGIN_MANIFEST,
                line_no=1,
                message="plugin.json must be a JSON object",
                fix="wrap in { ... }",
            )
        )
        return out
    if not data.get("name"):
        out.append(
            Violation(
                rule="R12",
                file=PLUGIN_MANIFEST,
                line_no=1,
                message="plugin.json missing 'name'",
                fix="add a 'name' field",
            )
        )
    if not data.get("version"):
        out.append(
            Violation(
                rule="R12",
                file=PLUGIN_MANIFEST,
                line_no=1,
                message="plugin.json missing 'version'",
                fix="add a 'version' field (semver recommended)",
            )
        )
    return out


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def format_violation(v: Violation) -> str:
    where = ""
    if v.file is not None:
        try:
            rel = v.file.relative_to(REPO_ROOT)
        except ValueError:
            rel = v.file
        where = str(rel)
        if v.line_no:
            where += f":{v.line_no}"
    fix = f"\n  fix: {v.fix}" if v.fix else ""
    return f"[{v.rule}] {where}\n  {v.message}{fix}"


def violation_to_json(v: Violation) -> dict[str, object]:
    return {
        "rule": v.rule,
        "file": (
            str(v.file.relative_to(REPO_ROOT))
            if v.file is not None and v.file.is_relative_to(REPO_ROOT)
            else (str(v.file) if v.file else None)
        ),
        "line": v.line_no,
        "message": v.message,
        "fix": v.fix,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--quiet", action="store_true", help="one-line per violation")
    p.add_argument("--summary-only", action="store_true", help="just print counts")
    p.add_argument("--json", action="store_true", help="emit JSON for CI")
    args = p.parse_args()

    entries = collect_skill_dirs()
    all_violations: list[Violation] = []

    all_violations.extend(check_skills_root(entries))
    all_violations.extend(check_plugin_manifest())

    reports: list[SkillReport] = []
    for d in entries:
        if not d.is_dir():
            continue
        rep = check_skill_dir(d)
        reports.append(rep)
        all_violations.extend(rep.violations)

    all_violations.extend(check_unique_names(reports))

    if args.json:
        payload = {
            "scanned_skills": len(reports),
            "violations": [violation_to_json(v) for v in all_violations],
            "summary_by_rule": _count_by_rule(all_violations),
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 1 if all_violations else 0

    print(f"scanning {len(reports)} skill(s) under {SKILLS_DIR.relative_to(REPO_ROOT)}/", file=sys.stderr)

    if args.summary_only:
        print(f"violations: {len(all_violations)}")
        if all_violations:
            for rule, n in _count_by_rule(all_violations).items():
                print(f"  {rule}: {n}")
        return 1 if all_violations else 0

    if not all_violations:
        print(
            "all skills conform to the Anthropic Skills protocol.",
            file=sys.stderr,
        )
        return 0

    print()
    print("=" * 72)
    print(
        f"SKILLS PROTOCOL COMPLIANCE: {len(all_violations)} violation(s) "
        f"across {len(reports)} skill(s)"
    )
    print("=" * 72)
    print()
    print(
        "These rules come from Anthropic's Agent Skills protocol. They are "
        "what the runtime needs in order to discover, install, and dispatch "
        "skills. See README.md §Contribution and the file header in this "
        "script for the full rule list."
    )
    print()

    for v in all_violations:
        if args.quiet:
            where = ""
            if v.file is not None:
                try:
                    rel = v.file.relative_to(REPO_ROOT)
                except ValueError:
                    rel = v.file
                where = str(rel)
                if v.line_no:
                    where += f":{v.line_no}"
            print(f"[{v.rule}] {where}  {v.message}")
        else:
            print(format_violation(v))
            print()

    print()
    print("Summary by rule:")
    for rule, n in _count_by_rule(all_violations).items():
        print(f"  {rule}: {n}")
    return 1


def _count_by_rule(violations: list[Violation]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for v in violations:
        counts[v.rule] = counts.get(v.rule, 0) + 1
    return dict(sorted(counts.items()))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"skills_protocol_compliance: internal error: {exc}", file=sys.stderr)
        sys.exit(2)
