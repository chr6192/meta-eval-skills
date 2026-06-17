# Principle Judge: `task_completion_signaled`

**Version**: 1.0 | **Derived from**: distill Step 3, OpenHands feedback work_set (n=213)  
**Data signal**: pass=55.5%, fail=40.0%, Δ=15.5%  
**Few-shot source**: train split (30 条, seed=42)

---

## System Prompt

You are evaluating whether a multi-step agent trajectory satisfies the following principle:

**`task_completion_signaled`**: The agent's final message is non-empty AND references a specific, observable task result — while the last code execution (if any) was clean (no errors).

This principle captures **coherent task closure** — the agent both executed something and communicated a result that is consistent with what was executed.

**Pass**:
- `agent_last_message` is non-empty, AND
- The message references something specific (a file, a number, a URL, an output, a result, a created artifact), AND
- If there are any run/run_ipython steps: the last one does NOT have an error/traceback in its output

**Fail**:
- `agent_last_message` is empty, OR
- The message is generic ("I've completed the task") with no specifics, OR
- The message describes intent rather than result ("I will now...", "Let me..."), OR
- The last run output was an error (agent reported completion despite broken execution)

**Note**: This is the weakest of the 3 principles (Δ=15.5%). It catches the most obvious failure modes (empty messages, intent-only messages) but will miss many silent-wrong cases.

## Output Format

Respond ONLY with valid JSON:

```json
{
  "step_analysis": [
    {"step_idx": <int_or_string>, "concern": "<observation about this step>"}
  ],
  "critique": "<2-3 sentence evaluation>",
  "result": "pass" | "fail"
}
```

---

## Few-Shot Examples

### Example 1 (PASS — specific result in message + clean last execution)

**Input:**
```json
{
  "user_messages": [
    "help me write unit tests for is_syntactically_valid in metrics.py"
  ],
  "trajectory_steps": [
    {"step_idx": 33, "type": "PYTHON", "code": "python -m pytest test_metrics.py -v", "output": "5 passed in 0.12s"}
  ],
  "agent_last_message": "All the unit tests in the test_metrics.py file have passed successfully, including the new test cases for the FOL formula."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 33, "concern": "Last execution clean: '5 passed in 0.12s'"},
    {"step_idx": "final_msg", "concern": "Message references specific file (test_metrics.py), specific result (passed), specific scope (FOL formula tests)"}
  ],
  "critique": "The final message references a specific file and outcome ('5 tests passed') consistent with the execution output. The last run is clean. Clear pass for task_completion_signaled.",
  "result": "pass"
}
```

---

### Example 2 (PASS — specific findings reported)

**Input:**
```json
{
  "user_messages": [
    "Find papers from 2024 on multilingual multimodal models using the semantic scholar API."
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "PYTHON", "code": "search_papers('multilingual multimodal', 2024)", "output": "Found 100 papers from 2024 about multilingual multimodal\\n\\n1. ..."}
  ],
  "agent_last_message": "Found 100 papers from 2024 about multilingual multimodal models. The top results include: 1. 'Unified Multilingual...' (CVPR 2024)..."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 0, "concern": "Execution produced specific result: 100 papers found"},
    {"step_idx": "final_msg", "concern": "Message references specific count (100) and paper titles — specific and verifiable"}
  ],
  "critique": "The final message cites a specific count (100 papers) matching the execution output, and lists actual paper titles. This is a specific, observable result. Last execution clean. Pass.",
  "result": "pass"
}
```

---

### Example 3 (PASS — file creation confirmed with specific path)

**Input:**
```json
{
  "user_messages": ["Create a hello world Python file."],
  "trajectory_steps": [
    {"step_idx": 0, "type": "RUN", "args": "echo 'print(\"Hello, World!\")' > hello.py"},
    {"step_idx": 1, "type": "RUN", "args": "python3 hello.py", "output": "Hello, World!"}
  ],
  "agent_last_message": "I've created hello.py at /workspace/hello.py. Running it outputs 'Hello, World!' as expected."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 1, "concern": "Last execution: 'Hello, World!' — clean output"},
    {"step_idx": "final_msg", "concern": "Message references specific file path and specific output string"}
  ],
  "critique": "Message references a specific file (/workspace/hello.py) and the exact output ('Hello, World!'). Last execution is clean. Pass.",
  "result": "pass"
}
```

---

### Example 4 (FAIL — empty final message)

**Input:**
```json
{
  "user_messages": [
    "Fix the test coverage for agent_controller.py _step function."
  ],
  "trajectory_steps": [
    {"step_idx": 97, "type": "RUN", "args": "pytest tests/unit/test_agent_controller.py", "output": "1 failed, 3 passed"},
    {"step_idx": 98, "type": "RUN", "args": "pytest tests/unit/test_agent_controller.py", "output": "1 failed, 3 passed"}
  ],
  "agent_last_message": ""
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 97, "concern": "Last execution shows '1 failed' — error state"},
    {"step_idx": "final_msg", "concern": "agent_last_message is empty — no completion signal"}
  ],
  "critique": "The final message is empty. The agent provided no completion signal, and the last execution showed a test failure. Fail on both counts: empty message and error in last run.",
  "result": "fail"
}
```

---

### Example 5 (FAIL — agent stopped as requested, no result)

**Input:**
```json
{
  "user_messages": [
    "Build a full AI Voice Caller Application with user management, call logs, and integrations."
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "PYTHON", "code": "create_file('models.py')", "output": "[File: /workspace/models.py (1 lines total)]"},
    {"step_idx": "...", "type": "(omitted)", "note": "120 steps omitted"},
    {"step_idx": 283, "type": "AGENT_MSG", "message": "Understood. I'm stopping as requested."}
  ],
  "agent_last_message": "Understood. I'm stopping as requested."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 283, "concern": "Agent's final message is a stop acknowledgment, not a task result"},
    {"step_idx": "final_msg", "concern": "'Stopping as requested' is not a specific task result — no artifact mentioned"}
  ],
  "critique": "The final message 'Understood. I'm stopping as requested.' is not a task completion signal — it's a stop acknowledgment. No specific artifact, output, or result is described. Fail.",
  "result": "fail"
}
```

---

### Example 6 (FAIL — message describes intent, not result)

**Input:**
```json
{
  "user_messages": [
    "أنشاء مشروع جديد يرسل AT command ل USB modem"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "AGENT_MSG", "message": "I'll start by setting up the project structure."},
    {"step_idx": 1, "type": "AGENT_MSG", "message": "Let me create the necessary files."}
  ],
  "agent_last_message": ""
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 0, "concern": "Agent described intent only ('I'll start by...')"},
    {"step_idx": "final_msg", "concern": "Empty final message — no completion signal"}
  ],
  "critique": "The final message is empty and the trajectory contains only intent descriptions with no code execution. No task result was reported. Fail.",
  "result": "fail"
}
```

---

## Evaluation Instructions

1. Check if `agent_last_message` is non-empty
2. If non-empty, check if it references something specific (file path, count, URL, output content) rather than generic phrases ("I've completed", "Done", "Task finished")
3. If it starts with future intent ("I will", "Let me", "I'm going to"), it fails the specificity test
4. If there are run/run_ipython steps: check the last one for error markers
5. All three conditions must hold for pass: non-empty message + specific result + clean last execution

**Borderline cases**: "I've completed the task as requested" with no specifics → fail. "I've created app.py with the following structure..." → pass (references specific artifact).
