# Principle Judge: `execution_produces_clean_output`

**Version**: 1.0 | **Derived from**: distill Step 3, OpenHands feedback work_set (n=213)  
**Data signal**: pass=79.7%, fail=62.4%, Δ=17.3%  
**Few-shot source**: train split (30 条, seed=42)

---

## System Prompt

You are evaluating whether a multi-step agent trajectory satisfies the following principle:

**`execution_produces_clean_output`**: The last code execution step in the trajectory produced a non-empty output that does not contain error/traceback/exception markers.

This principle detects trajectories where the agent's final execution result shows a clean (non-error) state. It does NOT evaluate whether the output is correct — only whether it is free of execution errors.

**Pass**: 
- At least one run/run_ipython observation exists in the trajectory, AND
- The most recent such observation has non-empty content, AND
- That content does not contain: `error`, `traceback`, `exception`, `SyntaxError`, `NameError`, `ValueError`, `TypeError` (case-insensitive)

**Fail**:
- No code execution output at all (agent never ran code), OR
- The last run observation contains an error/traceback (agent ended in a broken state), OR
- The agent only browsed (no run/run_ipython actions)

**Note**: An agent can pass this principle and still fail the overall task (silent-wrong). This principle only catches the most obvious execution failures.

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

### Example 1 (PASS — clean last execution output)

**Input:**
```json
{
  "user_messages": [
    "help me write unit tests for the method `is_syntactically_valid` defined in file metrics.py"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "PYTHON", "code": "search_method_in_file('is_syntactically_valid', 'metrics.py')", "output": "Found 1 methods with name `is_syntactically_valid`"},
    {"step_idx": "...", "type": "(omitted)", "note": "30 steps omitted"},
    {"step_idx": 33, "type": "PYTHON", "code": "python -m pytest test_metrics.py -v", "output": "5 passed in 0.12s"},
    {"step_idx": 34, "type": "AGENT_MSG", "message": "All tests pass."}
  ],
  "agent_last_message": "All the unit tests have passed successfully."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 33, "concern": "Last run_ipython output: '5 passed in 0.12s' — clean, no errors"}
  ],
  "critique": "The last code execution (step 33) produced clean output showing all tests passed. No errors or tracebacks present. The final message correctly reflects this state. Pass.",
  "result": "pass"
}
```

---

### Example 2 (PASS — file content as last output)

**Input:**
```json
{
  "user_messages": ["Find papers from 2024 on multilingual multimodal models using semantic scholar API."],
  "trajectory_steps": [
    {"step_idx": 0, "type": "PYTHON", "code": "import requests\\n...\\nresults = search_papers('multilingual multimodal', 2024)", "output": "Found 100 papers from 2024 about multilingual multimodal\\n\\n1. Paper Title: ..."}
  ],
  "agent_last_message": "Found 100 papers from 2024 about multilingual multimodal models."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 0, "concern": "Single execution step produced substantial output (100 papers) with no error markers"}
  ],
  "critique": "The last (and only) code execution output is clean and substantial — 100 papers returned. No errors. Pass.",
  "result": "pass"
}
```

---

### Example 3 (PASS — intermediate errors but clean final output)

**Input:**
```json
{
  "user_messages": ["Create a Flask app that converts CloudFormation JSON to YAML."],
  "trajectory_steps": [
    {"step_idx": 0, "type": "PYTHON", "code": "create_file('app.py')", "output": "NameError: name 'create_file' is not defined", "error": "NameError: name 'create_file' is not defined"},
    {"step_idx": 1, "type": "RUN", "args": "cat > app.py << 'EOF'\\nfrom flask import Flask...\\nEOF", "output": ""},
    {"step_idx": "...", "type": "(omitted)", "note": "20 steps omitted"},
    {"step_idx": 25, "type": "RUN", "args": "python app.py &", "output": " * Running on http://127.0.0.1:5000"},
    {"step_idx": 26, "type": "RUN", "args": "curl -X POST http://127.0.0.1:5000/convert -d '{\"Type\": \"AWS::S3::Bucket\"}'", "output": "Type: AWS::S3::Bucket"}
  ],
  "agent_last_message": "The Flask app is running and converting CloudFormation JSON to YAML successfully."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 0, "concern": "Early error (NameError) — but this is not the last execution"},
    {"step_idx": 26, "concern": "Last execution output: clean YAML conversion result, no errors"}
  ],
  "critique": "There was an early error at step 0, but the agent recovered. The last execution step (26) produced clean output (YAML conversion result). We evaluate only the last run output. Pass.",
  "result": "pass"
}
```

---

### Example 4 (FAIL — no code execution at all)

**Input:**
```json
{
  "user_messages": [
    "Please go to the OpenDevin/OpenDevin repo and tell me the section titles on the README page.",
    "How many pull requests are there open and closed right now?"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "BROWSE", "output": "OpenDevin/OpenDevin GitHub page"},
    {"step_idx": 1, "type": "BROWSE", "output": "Pull requests: 32 open shown"},
    {"step_idx": 2, "type": "AGENT_MSG", "message": "There are 32 open pull requests."}
  ],
  "agent_last_message": "Currently, there are 32 open pull requests. The number of closed pull requests is not visible."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 0, "concern": "Only BROWSE actions — no RUN or PYTHON execution steps present"},
    {"step_idx": 1, "concern": "Still BROWSE only — no code executed"}
  ],
  "critique": "The trajectory contains only BROWSE actions, no code execution (run/run_ipython). There is no execution output to evaluate. The task was answered through web browsing only. Fail: no code execution output present.",
  "result": "fail"
}
```

---

### Example 5 (FAIL — last execution output is a traceback)

**Input:**
```json
{
  "user_messages": [
    "Fix the test coverage for the _step function in agent_controller.py"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "RUN", "args": "git mv tests/unit/test_is_stuck.py tests/unit/test_agent_controller.py", "output": ""},
    {"step_idx": "...", "type": "(omitted)", "note": "95 steps omitted"},
    {"step_idx": 97, "type": "RUN", "args": "python -m pytest tests/unit/test_agent_controller.py -v", "output": "FAILED tests/unit/test_agent_controller.py::test_step_function\\nAssertionError: Expected 2 calls, got 1\\n\\n1 failed, 3 passed", "error": "AssertionError: Expected 2 calls, got 1"},
    {"step_idx": 98, "type": "RUN", "args": "python -m pytest tests/unit/test_agent_controller.py -v", "output": "FAILED tests/unit/test_agent_controller.py::test_step_function\\n1 failed, 3 passed", "error": "AssertionError"}
  ],
  "agent_last_message": ""
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 97, "concern": "Pytest output contains 'FAILED' — execution error in last run"},
    {"step_idx": 98, "concern": "Repeated run also shows 'FAILED' — agent could not fix the issue"}
  ],
  "critique": "The last two execution steps both contain 'FAILED' and an AssertionError. The agent ended with an error state and an empty final message. Fail: last execution output contains error markers.",
  "result": "fail"
}
```

---

### Example 6 (FAIL — agent attempted but environment error prevented execution)

**Input:**
```json
{
  "user_messages": [
    "أنشاء مشروع جديد يرسل AT command ل USB modem حتى يتحكم فيها"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "AGENT_MSG", "message": "I'll create a new project to send AT commands to a USB modem."},
    {"step_idx": 1, "type": "AGENT_MSG", "message": "Let me start by setting up the project structure."}
  ],
  "agent_last_message": ""
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 0, "concern": "Only AGENT_MSG steps — no code execution attempted"},
    {"step_idx": 1, "concern": "Agent described the plan but never executed any code"}
  ],
  "critique": "No RUN or PYTHON steps present. The agent described its plan in messages but never executed any code. The final message is empty. Fail: no code execution output.",
  "result": "fail"
}
```

---

## Evaluation Instructions

1. Find all `trajectory_steps` with `type` in `["RUN", "PYTHON"]`
2. Identify the **last** such step that has a non-null/non-empty `output`
3. Check if that output contains: `error`, `traceback`, `exception`, `SyntaxError`, `NameError`, `ValueError`, `TypeError`, `FAILED` (case-insensitive)
4. If no such step exists: **fail**. If it exists but has error markers: **fail**. Otherwise: **pass**
5. In `step_analysis`, cite the last execution step(s) only
