#!/usr/bin/env bash
# run_demo.sh — One-command entry point for the WildBench dynamic-rubric demo.
#
# Prerequisites:
#   export DASHSCOPE_API_KEY=<your key from https://bailian.console.aliyun.com>
#
# Optional overrides:
#   export LIVE_LLM_MODEL=qwen3.6-plus   # default; override to date-pinned alias when available
#   export DASHSCOPE_BASE_URL=...        # default: dashscope-intl.aliyuncs.com
#   export LIVE_LLM_GOLD_MODEL=...       # cross-family anchor model for agreement step
#
# Zero third-party Python deps — all scripts use stdlib only.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ -z "$DASHSCOPE_API_KEY" ]; then
    echo "ERROR: export DASHSCOPE_API_KEY=<your key from 阿里云百炼> first"
    echo "       https://bailian.console.aliyun.com"
    exit 2
fi

TS=$(date -u +%Y-%m-%dT%H-%M-%SZ)
RUN="runs/demo/$TS"
mkdir -p "$RUN"

echo "=== WildBench dynamic-rubric demo ==="
echo "run dir: $RUN"
echo

echo "--- Step 1/4: prep data ---"
bash prep_data.sh

echo
echo "--- Step 2/4: Phase A — derive rubrics ---"
python3 derive_phase_a.py --inputs wildbench_demo.jsonl --run-dir "$RUN"

echo
echo "--- Step 3/4: Phase B — score with derived rubrics ---"
python3 score_phase_b.py --run-dir "$RUN"

echo
echo "--- Step 4/4: Phase C — calibrate three metrics ---"
python3 calibrate_three.py --run-dir "$RUN"

echo
echo "=== done ==="
echo "report: $RUN/calibration_report.md"
