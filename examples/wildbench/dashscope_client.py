"""DashScope qwen3.6-plus client — stdlib only, no third-party deps.

DashScope OpenAI-compatible endpoint accepts standard Chat Completions JSON.
We POST with urllib.request to avoid pulling in the openai SDK, keeping
examples/wildbench/ aligned with META-AGENTS.md §3.4 精神 (zero third-party
Python deps in skill scripts).

Model alias caveat (§2.5 compliance):
    DashScope currently does not expose a date-pinned alias for qwen3.6-plus
    (e.g. qwen3.6-plus-20260301). This is a vendor limitation, not a design
    choice. We expose LIVE_LLM_MODEL so the user can override to any snapshot
    alias the vendor makes available in the future. The alias compromise is
    documented here and in examples/wildbench/README.md.
"""

import http.client
import json
import os
import time
import urllib.error
import urllib.request

# THRESHOLDS / PARAMS:
#   MODEL env default — user-overridable to a date-pinned snapshot when vendor
#   provides one. Using "qwen3.6-plus" as fallback; no justification required
#   for a default string, but see README alias caveat.
MODEL = os.environ.get("LIVE_LLM_MODEL", "qwen3.6-plus")
BASE_URL = os.environ.get(
    "DASHSCOPE_BASE_URL",
    # Default to CN endpoint; override to dashscope-intl.aliyuncs.com for international keys.
    "https://dashscope.aliyuncs.com/compatible-mode/v1",
)


def _is_qwen3(model: str) -> bool:
    """Detect Qwen3-series models that require enable_thinking to be set explicitly."""
    return "qwen3" in model.lower()


def chat_json(
    prompt: str,
    max_tokens: int = 2048,
    max_retries: int = 2,
    retry_backoff_sec: float = 1.0,
) -> dict:
    """One-shot JSON-mode call; returns parsed dict.

    Retries on 5xx / network errors (max_retries default 2). Raises on 4xx
    or final retry exhaustion — caller (run_batch) records as error.

    Qwen3 note: Qwen3-series models default to thinking mode (extended CoT),
    which is incompatible with response_format=json_object on the DashScope
    endpoint. We auto-set enable_thinking=False for qwen3.x models so the
    call returns a clean JSON string. Set LIVE_LLM_MODEL to a non-qwen3 model
    to disable this behaviour.
    """
    api_key = os.environ.get("DASHSCOPE_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "DASHSCOPE_API_KEY not set. "
            "Export it before running: export DASHSCOPE_API_KEY=<your key>"
        )
    payload: dict = {
        "model": MODEL,
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if _is_qwen3(MODEL):
        # Qwen3 thinking mode is off by default for structured JSON calls;
        # explicit flag required to prevent connection-close on DashScope CN endpoint.
        payload["enable_thinking"] = False
    body = json.dumps(payload).encode("utf-8")
    last_err = None
    for attempt in range(max_retries + 1):
        try:
            # Re-build request each attempt (urllib Request is not reusable after read)
            req = urllib.request.Request(
                f"{BASE_URL}/chat/completions",
                data=body,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return json.loads(data["choices"][0]["message"]["content"])
        except urllib.error.HTTPError as e:
            retriable = (500 <= e.code < 600) or e.code == 429
            if retriable and attempt < max_retries:
                wait = retry_backoff_sec * (2 ** attempt)  # exponential backoff
                if e.code == 429:
                    wait = max(wait, 5.0)  # at least 5s on rate-limit
                time.sleep(wait)
                continue
            raise
        except (
            urllib.error.URLError,
            TimeoutError,
            http.client.RemoteDisconnected,
            http.client.HTTPException,
            ConnectionResetError,
            ConnectionError,
        ) as e:
            last_err = e
            if attempt < max_retries:
                wait = retry_backoff_sec * (2 ** attempt)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError(f"unreachable; last_err={last_err}")
