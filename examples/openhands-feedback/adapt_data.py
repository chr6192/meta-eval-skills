"""按 skills/distill/SKILL.md §Step 0 升级版适配 OpenHands work_set.json
to nested {user_messages[], trajectory_steps[], agent_last_message, label} JSONL.

不压: 中位 87 KB ≪ qwen3.6-plus 1M token 上下文 (~4 MB); 30 KB 是 deprecated 时代的
      扁平 string 经验值, 对 nested dict 结构不适用。
不扁平: 保留 step_idx + (action, observation) 配对结构 — step_idx 丢失会让 judge
       无法推理 "step n 的错如何导致 step n+5 失败"。
超大 trim: 单 step output 超 STEP_OUTPUT_LIMIT 时保留 head + tail, 不整体截断。

用法:
  python3 adapt_data.py work_set.json adapted.jsonl
  python3 adapt_data.py work_set.json adapted.jsonl --ids 9,22,97   # 只适配指定 id
"""

import json
import sys
import re

# THRESHOLDS (来源: work_set.json 分析, 中位 step output ~1 KB, p99 ~40 KB)
STEP_OUTPUT_LIMIT = 5000   # 单 step output 字符上限: p99 ~40 KB, trim 到 5 KB 保 head+tail
OUTLIER_SIZE_KB = 500      # 整条 trajectory nested steps > 500 KB 才做 step-level trim

OPENHANDS_DROP_ACTIONS = frozenset({
    "change_agent_state", "initialize", "noop",
})
OPENHANDS_DROP_OBSERVATIONS = frozenset({
    "agent_state_changed", "null", "noop",
})

# action → step type 映射表
ACTION_TYPE_MAP = {
    "run":              "RUN",
    "run_ipython":      "PYTHON",
    "browse":           "BROWSE",
    "browse_interactive": "BROWSE",
    "read":             "FILE_READ",
    "write":            "FILE_WRITE",
    "edit":             "FILE_WRITE",
    "message":          "AGENT_MSG",
    "finish":           "FINISH",
    "reject":           "FINISH",
    "error":            "ERROR",
}


def trim_content(content: str, limit: int = STEP_OUTPUT_LIMIT) -> str:
    """保留 head + tail, 中间截断。"""
    if not content or len(content) <= limit:
        return content
    half = limit // 2
    head = content[:half]
    tail = content[-half:]
    trimmed = len(content) - limit
    return f"{head}\n... [{trimmed} chars trimmed] ...\n{tail}"


def parse_extras(extras) -> dict:
    """从 extras 字段提取 command/code/thought 等。"""
    if not extras:
        return {}
    if isinstance(extras, dict):
        return extras
    if isinstance(extras, str):
        try:
            return json.loads(extras)
        except Exception:
            return {"raw": extras[:200]}
    return {}


def extract_user_messages(item: dict) -> list:
    """所有 role=user 消息 (含顶层 user_request 当首条)。"""
    msgs = []
    req = item.get("user_request", "")
    if req:
        msgs.append(req)
    for ev in item.get("full_trajectory", []):
        if ev.get("source") == "user" and ev.get("action") == "message":
            content = ev.get("content", "")
            if content and content != "None" and content not in msgs:
                msgs.append(content)
    return msgs


def to_steps(traj: list, do_trim: bool = False) -> list:
    """折叠 OpenHands events 为 step-aware list, 保留 action↔observation 配对。

    drop 低信息事件 (agent_state_changed / initialize / noop).
    每个 step dict:
      {step_idx, type, [args|code|url], output, error, source}
    """
    steps = []
    step_idx = 0
    pending: dict | None = None  # 等待配对的 action event

    for ev in traj:
        action = ev.get("action") or "None"
        obs = ev.get("observation") or "None"
        source = ev.get("source", "")
        content = ev.get("content", "") or ""
        if content == "None":
            content = ""
        extras = parse_extras(ev.get("extras"))

        # ---- drop 低信息事件 ----
        if action in OPENHANDS_DROP_ACTIONS:
            continue
        if obs in OPENHANDS_DROP_OBSERVATIONS:
            continue

        # ---- action 事件: 创建 pending step ----
        if action != "None" and source in ("agent", "user"):
            step_type = ACTION_TYPE_MAP.get(action, action.upper())

            # 从 extras 提取关键字段
            cmd = extras.get("command", "") or ""
            code = extras.get("code", "") or ""
            thought = extras.get("thought", "") or ""
            url = extras.get("url", "") or ""

            step = {
                "step_idx": step_idx,
                "type": step_type,
                "source": source,
            }
            if cmd:
                step["args"] = cmd[:500]
            if code:
                step["code"] = code[:2000]
            if url:
                step["url"] = url[:300]
            if thought:
                step["thought"] = thought[:300]
            # message content (AGENT_MSG / user message)
            if action == "message" and content:
                step["message"] = content[:500]
            if action == "finish" and content:
                step["message"] = content[:500]

            step["output"] = None
            step["error"] = None
            pending = step
            continue

        # ---- observation 事件: 配对到 pending step ----
        if obs != "None":
            output_content = trim_content(content, STEP_OUTPUT_LIMIT) if do_trim else content
            error_val = None

            # 判断是否有 error 信号
            if content and any(kw in content.lower() for kw in
                               ["error", "traceback", "exception", "syntaxerror",
                                "nameerror", "valueerror", "typeerror"]):
                # 提取首行错误描述
                first_line = content.strip().splitlines()[0] if content.strip() else ""
                if any(kw in first_line.lower() for kw in
                       ["error", "traceback", "exception"]):
                    error_val = first_line[:200]

            if pending is not None:
                pending["output"] = output_content
                pending["error"] = error_val
                steps.append(pending)
                step_idx += 1
                pending = None
            else:
                # orphan observation (no matching action) — 记为独立步骤
                obs_type = ACTION_TYPE_MAP.get(obs, obs.upper())
                steps.append({
                    "step_idx": step_idx,
                    "type": obs_type,
                    "source": "environment",
                    "output": output_content,
                    "error": error_val,
                })
                step_idx += 1

    # 未配对的末尾 action
    if pending is not None:
        steps.append(pending)

    return steps


def adapt_one(item: dict) -> dict:
    traj = item.get("full_trajectory", [])

    # 估算 nested steps 体积
    raw_size = sum(len(str(ev)) for ev in traj)
    do_trim = raw_size > OUTLIER_SIZE_KB * 1024

    return {
        "id": item["id"],
        "user_messages": extract_user_messages(item),
        "trajectory_steps": to_steps(traj, do_trim=do_trim),
        "agent_last_message": item.get("agent_last_message", "") or "",
        "label": item["label"].lower(),  # normalize: 'Pass'→'pass', 'Fail'→'fail'
    }


def main():
    if len(sys.argv) < 3:
        print("Usage: python3 adapt_data.py <work_set.json> <out.jsonl> [--ids 9,22,97]")
        sys.exit(1)

    in_path = sys.argv[1]
    out_path = sys.argv[2]
    filter_ids: set | None = None
    if "--ids" in sys.argv:
        idx = sys.argv.index("--ids") + 1
        filter_ids = set(int(x) for x in sys.argv[idx].split(","))

    print(f"Loading {in_path}...", file=sys.stderr)
    with open(in_path) as f:
        items = json.load(f)

    if filter_ids:
        items = [i for i in items if i["id"] in filter_ids]
        print(f"Filtered to {len(items)} items", file=sys.stderr)

    written = 0
    with open(out_path, "w") as out:
        for item in items:
            adapted = adapt_one(item)
            out.write(json.dumps(adapted, ensure_ascii=False) + "\n")
            written += 1
            if written % 20 == 0:
                print(f"  {written}/{len(items)} done...", file=sys.stderr)

    print(f"Done: {written} items → {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
