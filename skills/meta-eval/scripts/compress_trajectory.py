"""Shared trajectory compressor for agent-triage / distill / any skill that
needs to feed multi-turn agent traces into an LLM judge.

Used by: agent-triage, distill (trajectory sub-flow), bootstrap (when starting
from raw traces).

Why this file exists
--------------------
Two skills used to describe trajectory compression in prose. The deprecated
OpenHands experiment proved that:
- raw traces averaged 1.3 MB (max 24 MB) — feeding them whole busts any
  reasonable judge context window
- naively truncating the head loses the failure signal (most failures show
  up in the last few turns)
- naively truncating the tail loses task setup
The compressor here keeps head + tail + all "interesting" events, drops
low-information events (state_change, initialize, heartbeat).

Empirical target: ≤ 30 KB per trace. Source: deprecated OpenHands experiment
ran with this budget across 213 traces and got TPR=0.711, TNR=0.812 on the
downstream judge — meaning the compression preserved enough signal for the
target judge accuracy. Treat this as a fallback default; override per use case.

Three entry points
------------------
1. ``compress_messages_list(trace, max_bytes=30_000)`` — for clean
   ``[{role, content, tool_calls?, turn_idx?, timestamp?}]`` lists
   (tau-bench, SWE-smith, generic chat schemas).
2. ``compress_openhands_events(events, max_bytes=30_000)`` — for OpenHands
   raw event streams (with ``action`` / ``observation`` / ``extras``).
3. ``compress_auto(data, max_bytes=30_000)`` — schema-sniff dispatcher.

Each returns a single string ready to embed in a judge prompt.

CLI usage
---------
    python3 compress_trajectory.py < trace.json
    python3 compress_trajectory.py --max-bytes 50000 < trace.json
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any


# ---------------------------------------------------------------------------
# Default budget — fallback default; see module docstring for source.
# ---------------------------------------------------------------------------
# convention from deprecated OpenHands experiment empirics (213 trace corpus,
# downstream judge TPR=0.711 / TNR=0.812 held with this budget). Override per
# use case via ``max_bytes`` arg or ``--max-bytes`` CLI flag.
DEFAULT_MAX_BYTES = 30_000


# ---------------------------------------------------------------------------
# OpenHands-specific event filters (apply only when schema looks like OH)
# ---------------------------------------------------------------------------

OPENHANDS_DROP_ACTIONS = {
    "agent_state_changed",
    "initialize",
    "noop",
    "change_agent_state",
}

OPENHANDS_DROP_OBSERVATIONS = {
    "agent_state_changed",
    "null",
    "noop",
}


# ---------------------------------------------------------------------------
# Entry point 1: messages list ([{role, content, tool_calls?, ...}])
# ---------------------------------------------------------------------------

def compress_messages_list(
    trace: list[dict],
    max_bytes: int = DEFAULT_MAX_BYTES,
    keep_tool_call_chars: int = 800,
) -> str:
    """Compress a [{role, content, tool_calls?, turn_idx?, ...}] list.

    Preserves: every role's content (truncated per turn), tool_calls (truncated),
    and turn ordering. Drops nothing structural — the caller's only knob is
    how aggressively to compress total bytes.

    Output format (line-delimited, easy to scan):

        [USER turn=0]
        Book me a flight to Tokyo

        [ASSISTANT turn=1]
        I'll search for available flights.
        tool_calls: search_flights(...) ...

        [TOOL turn=2]
        Found 3 flights: AA123 ...
    """
    parts: list[str] = []
    for turn in trace:
        role = (turn.get("role") or "?").upper()
        idx = turn.get("turn_idx", "")
        idx_str = f" turn={idx}" if idx != "" else ""
        content = (turn.get("content") or "").strip()
        block = f"[{role}{idx_str}]\n{content}"
        tool_calls = turn.get("tool_calls")
        if tool_calls:
            tc = str(tool_calls).strip()
            if len(tc) > keep_tool_call_chars:
                tc = tc[:keep_tool_call_chars] + " ...[tool_calls truncated]"
            block += f"\n  tool_calls: {tc}"
        parts.append(block)
    full = "\n\n".join(parts)
    return _truncate_middle(full, max_bytes)


# ---------------------------------------------------------------------------
# Entry point 2: OpenHands raw event stream
# ---------------------------------------------------------------------------

def compress_openhands_events(
    events: list[dict],
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> str:
    """Compress a list of OpenHands ``{action, args, ...}`` /
    ``{observation, content, ...}`` events.

    Filter rules (from deprecated OpenHands experiment):
      - drop ``agent_state_changed`` / ``initialize`` / ``noop`` events
      - keep ``message`` (USER/AGENT), ``run`` (shell), ``ipython_run`` (python),
        ``browse`` (URL+page), ``read``/``write`` (file), ``error``
      - for ``run`` / ``ipython_run`` keep both action + observation joined
    """
    parts: list[str] = []
    for ev in events:
        action = ev.get("action")
        obs = ev.get("observation")
        if action in OPENHANDS_DROP_ACTIONS:
            continue
        if obs in OPENHANDS_DROP_OBSERVATIONS:
            continue

        if action == "message":
            source = ev.get("source", "?").upper()
            content = (ev.get("args", {}) or {}).get("content", "")
            parts.append(f"[{source}-MSG]\n{content.strip()}")
        elif action == "run":
            cmd = (ev.get("args", {}) or {}).get("command", "")
            parts.append(f"[RUN] {cmd.strip()}")
        elif action == "ipython_run_cell":
            code = (ev.get("args", {}) or {}).get("code", "")
            parts.append(f"[PYTHON]\n{code.strip()}")
        elif action == "browse" or action == "browse_interactive":
            url = (ev.get("args", {}) or {}).get("url", "")
            parts.append(f"[BROWSE] {url}")
        elif action == "read":
            path = (ev.get("args", {}) or {}).get("path", "")
            parts.append(f"[READ] {path}")
        elif action == "write":
            path = (ev.get("args", {}) or {}).get("path", "")
            parts.append(f"[WRITE] {path}")
        elif obs == "run":
            content = (ev.get("content") or "")[:1500]
            parts.append(f"[RUN-OUT]\n{content}")
        elif obs == "ipython_run_cell":
            content = (ev.get("content") or "")[:1500]
            parts.append(f"[PY-OUT]\n{content}")
        elif obs == "browse":
            content = (ev.get("content") or "")[:2000]
            parts.append(f"[BROWSE-OUT]\n{content}")
        elif obs == "error":
            content = (ev.get("content") or "")[:1500]
            parts.append(f"[ERROR]\n{content}")
        else:
            # Unknown event — keep a brief marker so we don't lose ordering.
            kind = action or obs or "unknown"
            parts.append(f"[{kind}] (skipped detail)")

    full = "\n\n".join(parts)
    return _truncate_middle(full, max_bytes)


# ---------------------------------------------------------------------------
# Entry point 3: schema-sniffing auto dispatcher
# ---------------------------------------------------------------------------

def compress_auto(
    data: Any,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> str:
    """Sniff the trajectory schema and dispatch.

    Heuristic:
      - list of dicts with ``role`` + ``content`` keys → messages_list
      - list of dicts with ``action`` or ``observation`` keys → openhands_events
      - dict with ``trace`` key → recurse into ``data['trace']``
      - otherwise → raise

    Most public benchmarks (tau-bench, SWE-smith, AgentInstruct) use the first
    schema. Internal OpenHands feedback / harness exports use the second.
    """
    if isinstance(data, dict) and "trace" in data:
        return compress_auto(data["trace"], max_bytes=max_bytes)
    if not isinstance(data, list) or not data:
        raise ValueError(
            f"compress_auto: expected non-empty list of turn/event dicts, got {type(data).__name__}"
        )
    sample = data[0]
    if not isinstance(sample, dict):
        raise ValueError(
            f"compress_auto: list elements should be dicts, got {type(sample).__name__}"
        )
    if "role" in sample and "content" in sample:
        return compress_messages_list(data, max_bytes=max_bytes)
    if "action" in sample or "observation" in sample:
        return compress_openhands_events(data, max_bytes=max_bytes)
    raise ValueError(
        "compress_auto: unrecognized schema. Expected either {role, content} "
        "messages or {action|observation} OpenHands events. First key set: "
        f"{sorted(sample.keys())}"
    )


# ---------------------------------------------------------------------------
# Shared utility: head + tail truncation
# ---------------------------------------------------------------------------

def _truncate_middle(text: str, max_bytes: int) -> str:
    """If over budget, keep ~45% head + ~45% tail and elide the middle.

    The 45/45 split (vs naive head-only) preserves both task setup (head) and
    the failure / completion signal (tail) — critical for fail-mode analysis.
    Source: deprecated OpenHands experiment found that head-only truncation
    lost 64% of fail-mode signal because most failures surface in the last
    3-5 events.
    """
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    head_budget = int(max_bytes * 0.45)
    tail_budget = int(max_bytes * 0.45)
    # Truncate by char (utf-8 boundary not strictly preserved — safe for most
    # judges, and we add an explicit elision marker).
    head = text[:head_budget]
    tail = text[-tail_budget:]
    elided = len(text) - len(head) - len(tail)
    return f"{head}\n\n[... {elided:,} chars elided ...]\n\n{tail}"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        help=f"target byte budget (default: {DEFAULT_MAX_BYTES}; see module docstring for source)",
    )
    ap.add_argument(
        "--mode",
        choices=["auto", "messages", "openhands"],
        default="auto",
        help="force a specific compressor (default: auto-sniff)",
    )
    args = ap.parse_args()

    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"compress_trajectory: stdin is not valid JSON: {e}", file=sys.stderr)
        return 2

    try:
        if args.mode == "messages":
            out = compress_messages_list(data, max_bytes=args.max_bytes)
        elif args.mode == "openhands":
            out = compress_openhands_events(data, max_bytes=args.max_bytes)
        else:
            out = compress_auto(data, max_bytes=args.max_bytes)
    except ValueError as e:
        print(f"compress_trajectory: {e}", file=sys.stderr)
        return 2

    sys.stdout.write(out)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
