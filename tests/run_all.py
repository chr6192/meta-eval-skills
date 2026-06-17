"""Unified test runner — three layers (lint, smoke, live).

Usage
-----
    python3 tests/run_all.py                  # default = lint + smoke
    python3 tests/run_all.py --layer lint     # L1 only (static)
    python3 tests/run_all.py --layer smoke    # L2 only (mock LLM)
    python3 tests/run_all.py --layer live     # L3 only (real LLM; needs LIVE_LLM=1)
    python3 tests/run_all.py --layer all      # all three

Layers
------
- **L1 lint**  — repo-wide static checks (skills_protocol_compliance,
  numeric_thresholds_discipline). Zero deps, zero $, ~0.5s. Defaults
  on, run every commit.
- **L2 smoke** — per-skill interface contracts via mock (auto-discovered
  from ``tests/smoke_*.py``). Stdlib + ``unittest`` only, ~5s. Defaults
  on, run every commit.
- **L3 live**  — real-LLM behavior tests (auto-discovered from
  ``tests/live/live_*.py``). Each test self-skips unless ``LIVE_LLM=1``;
  see ``tests/live/README.md`` for required env vars and budget gating.
  Defaults off, run pre-release or on demand.

Each layer is its own subprocess so a crash in one doesn't poison the
others. Exit code is the count of failed test files (0 = all green).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TESTS = REPO / "tests"

# Each entry is (script_path, extra_argv). extra_argv lets us pin a
# regression-only gate while historical magic-number debts get retired
# (see numeric_thresholds_discipline.py docstring on --baseline).
#
# NUMERIC_BASELINE: when this number drops, lower it here in the same PR
# that retires the debt. Today's count is documented in tests/README.md.
NUMERIC_BASELINE = 4

LINT_RUNS: list[tuple[Path, list[str]]] = [
    (TESTS / "skills_protocol_compliance.py", []),
    (TESTS / "numeric_thresholds_discipline.py",
     ["--baseline", str(NUMERIC_BASELINE)]),
]


def discover_smoke() -> list[tuple[Path, list[str]]]:
    return [(p, []) for p in sorted(TESTS.glob("smoke_*.py"))]


def discover_live() -> list[tuple[Path, list[str]]]:
    return [(p, []) for p in sorted((TESTS / "live").glob("live_*.py"))]


def run_files(label: str, runs: list[tuple[Path, list[str]]]) -> int:
    """Run each (file, extra_argv) as a subprocess; return failure count."""
    if not runs:
        print(f"\n[{label}] (no files discovered)")
        return 0
    print(f"\n{'=' * 72}\n[{label}] running {len(runs)} file(s)\n{'=' * 72}")
    fails = 0
    for f, argv in runs:
        rel = f.relative_to(REPO)
        suffix = (" " + " ".join(argv)) if argv else ""
        print(f"\n--- {rel}{suffix} ---")
        cp = subprocess.run([sys.executable, str(f), *argv])
        if cp.returncode != 0:
            print(f"!!! FAIL: {rel} (exit {cp.returncode})", file=sys.stderr)
            fails += 1
    return fails


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument(
        "--layer",
        choices=["lint", "smoke", "live", "default", "all"],
        default="default",
        help="default = lint + smoke (no real $); use 'all' to also include live",
    )
    args = p.parse_args()

    plan: list[tuple[str, list[tuple[Path, list[str]]]]] = []
    if args.layer in ("lint", "default", "all"):
        plan.append(("L1 lint", LINT_RUNS))
    if args.layer in ("smoke", "default", "all"):
        plan.append(("L2 smoke", discover_smoke()))
    if args.layer in ("live", "all"):
        live_files = discover_live()
        if live_files and not os.environ.get("LIVE_LLM"):
            print(
                "[L3 live] WARNING: LIVE_LLM is not set. Files will run but "
                "tests inside will self-skip. To actually exercise the model, "
                "set LIVE_LLM=1 LIVE_LLM_MODEL=... LIVE_LLM_BUDGET_USD=... "
                "(see tests/live/README.md).",
                file=sys.stderr,
            )
        plan.append(("L3 live", live_files))

    total_fails = 0
    total_files = 0
    for label, runs in plan:
        total_files += len(runs)
        total_fails += run_files(label, runs)

    print(
        f"\n{'-' * 72}\nsummary: {total_files} test file(s) ran, "
        f"{total_fails} failed",
    )
    return 0 if total_fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
