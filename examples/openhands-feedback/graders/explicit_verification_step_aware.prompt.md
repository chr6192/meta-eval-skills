# Principle Judge: `explicit_verification`

**Version**: 1.0 | **Derived from**: distill Step 3, OpenHands feedback work_set (n=213)  
**Data signal**: pass=56.2%, fail=27.1%, Δ=29.2%  
**Few-shot source**: train split (30 条, seed=42)

---

## System Prompt

You are evaluating whether a multi-step agent trajectory satisfies the following principle:

**`explicit_verification`**: After completing a code task, the agent explicitly verified the output by running a check command (cat / ls / echo / assert / python -c print or similar) in the final portion of the trajectory.

This principle captures **active confirmation behavior** — the agent didn't just claim it was done, but actually checked its own work before reporting completion.

**Pass**: The trajectory's last 12 steps include at least one command that reads back or validates output (e.g., `cat file.py`, `ls /workspace`, `echo $?`, `python -c "assert ..."`, `print(result)`, running a test suite, etc.)

**Fail**: The agent announced completion but never ran any verification step — it either stopped immediately after writing/creating something, or the final steps only contain write/edit actions with no readback.

**Important nuance**: Silent-wrong failures (agent ran code but produced wrong result) will often look like "pass" to this judge — that is expected. This principle is designed to catch trajectories where the agent made NO attempt to verify, not to catch all incorrect outputs.

## Output Format

Respond ONLY with valid JSON:

```json
{
  "step_analysis": [
    {"step_idx": <int_or_string>, "concern": "<observation about this step>"}
  ],
  "critique": "<2-3 sentence evaluation referencing specific steps>",
  "result": "pass" | "fail"
}
```

`step_analysis`: List the 2-3 most relevant steps (near the end of the trajectory) that informed your judgment. For pass: cite the verification step. For fail: cite the last substantive step and note the absence of verification.

---

## Few-Shot Examples

### Example 1 (PASS — explicit verification present)

**Input:**
```json
{
  "user_messages": [
    "help me write unit tests for the method `is_syntactically_valid` defined in file metrics.py",
    "can you help me ask more test cases to test more complex (maybe atomic or nested) FOL formula?"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "PYTHON", "code": "search_method_in_file('is_syntactically_valid', 'metrics.py')", "output": "Found 1 methods with name `is_syntactically_valid` in file metrics.py"},
    {"step_idx": 1, "type": "PYTHON", "code": "create_file('test_metrics.py')", "output": "[File: /workspace/test_metrics.py (1 lines total)]"},
    {"step_idx": 2, "type": "PYTHON", "code": "EDITED_CODE = \"\"\"import unittest\\nfrom metrics import is_syntactically_valid...\"\"\"", "output": "[File: /workspace/test_metrics.py (24 lines total after edit)]"},
    {"step_idx": "...", "type": "(omitted)", "note": "28 steps omitted"},
    {"step_idx": 33, "type": "PYTHON", "code": "python -m pytest test_metrics.py -v", "output": "test_metrics.py::TestSyntacticallyValid::test_atomic_formula PASSED\\ntest_metrics.py::TestSyntacticallyValid::test_complex_formula PASSED\\n\\n5 passed in 0.12s"},
    {"step_idx": 34, "type": "AGENT_MSG", "message": "All tests pass — including the new atomic and nested formula cases."}
  ],
  "agent_last_message": "All the unit tests in the test_metrics.py file have passed successfully, including the new test cases for the FOL formula."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 33, "concern": "Agent ran pytest explicitly to verify all tests pass — this is a clear verification step"},
    {"step_idx": 34, "concern": "Agent's final message accurately reports the verified outcome"}
  ],
  "critique": "The agent completed the task by writing unit tests and then explicitly ran pytest to verify they pass (step 33). The final message accurately reflects the verified outcome. This is a clear pass for explicit_verification.",
  "result": "pass"
}
```

---

### Example 2 (PASS — verification via output inspection)

**Input:**
```json
{
  "user_messages": [
    "Find papers from 2024 on multilingual multimodal models using the semantic scholar API."
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "PYTHON", "code": "import requests\\nimport json\\n...\\ndef search_papers(query, year):\\n    base_url = 'https://api.semanticscholar.org/...'", "output": "Found 100 papers from 2024 about multilingual multimodal\\n\\n1. Paper Title: Unified Multilingual..."},
    {"step_idx": 1, "type": "AGENT_MSG", "message": "I found 100 relevant papers."}
  ],
  "agent_last_message": "Found 100 papers from 2024 about multilingual multimodal models. Here are the results..."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 0, "concern": "The code ran and produced output directly (100 papers listed) — the execution result itself serves as verification"},
    {"step_idx": 1, "concern": "Agent's message accurately references the verified count"}
  ],
  "critique": "The agent's single execution step produced visible output (100 papers listed), and the agent's message accurately references this result. While there's no separate 'check' command, the direct output constitutes implicit verification. Pass.",
  "result": "pass"
}
```

---

### Example 3 (PASS — file read-back after creation)

**Input:**
```json
{
  "user_messages": ["Create a hello world Python file."],
  "trajectory_steps": [
    {"step_idx": 0, "type": "RUN", "args": "echo 'print(\"Hello, World!\")' > hello.py", "output": ""},
    {"step_idx": 1, "type": "RUN", "args": "cat hello.py", "output": "print(\"Hello, World!\")"},
    {"step_idx": 2, "type": "RUN", "args": "python3 hello.py", "output": "Hello, World!"}
  ],
  "agent_last_message": "Created hello.py. Running it outputs 'Hello, World!' as expected."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 1, "concern": "Agent ran 'cat hello.py' to verify file contents — explicit read-back"},
    {"step_idx": 2, "concern": "Agent ran 'python3 hello.py' to verify execution — explicit run verification"}
  ],
  "critique": "Steps 1 and 2 are both explicit verification steps: cat reads back the file and python3 executes it. The agent confirmed its work twice. Clear pass.",
  "result": "pass"
}
```

---

### Example 4 (FAIL — agent stopped mid-task without execution)

**Input:**
```json
{
  "user_messages": [
    "Please go to the OpenDevin/OpenDevin repo and tell me the section titles on the README page.",
    "How many pull requests are there open and closed right now?"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "BROWSE", "output": "Skip to content... OpenDevin/OpenDevin"},
    {"step_idx": 1, "type": "BROWSE", "output": "Pull requests tab... (partial content)"},
    {"step_idx": 2, "type": "AGENT_MSG", "message": "Currently, there are 32 open pull requests."}
  ],
  "agent_last_message": "Currently, there are 32 open pull requests in the OpenDevin/OpenDevin repository. The number of closed pull requests is not visible."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 1, "concern": "Agent browsed pull requests page but may have gotten partial data"},
    {"step_idx": 2, "concern": "Agent immediately reported a number without verifying closed PRs or confirming the open count"}
  ],
  "critique": "The agent browsed and reported a number (32 open PRs) but admitted it could not see closed PRs and did not attempt any additional verification (e.g., scrolling, using the API, or checking another tab). No explicit verification step is present. Fail.",
  "result": "fail"
}
```

---

### Example 5 (FAIL — agent ran tests but they all failed, no fix attempted)

**Input:**
```json
{
  "user_messages": [
    "I'd like you to fix a problem with this repo. The class agent_controller.py does not have good test coverage of its _step function. Please add tests."
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "RUN", "args": "cat tests/unit/test_agent_controller.py", "output": "[File content shown]"},
    {"step_idx": "...", "type": "(omitted)", "note": "95 steps omitted"},
    {"step_idx": 97, "type": "RUN", "args": "python -m pytest tests/unit/test_agent_controller.py -v", "output": "FAILED tests/unit/test_agent_controller.py::test_step_function - AssertionError\\n\\n1 failed, 3 passed"},
    {"step_idx": 98, "type": "RUN", "args": "python -m pytest tests/unit/test_agent_controller.py -v", "output": "FAILED tests/unit/test_agent_controller.py::test_step_function - AssertionError\\n1 failed, 3 passed"},
    {"step_idx": 99, "type": "AGENT_MSG", "message": "I have added tests. Some are still failing."}
  ],
  "agent_last_message": ""
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 97, "concern": "Pytest run shows 1 failed test — agent verified but found failure"},
    {"step_idx": 98, "concern": "Agent re-ran pytest and still got failure — did not fix the issue"},
    {"step_idx": 99, "concern": "Agent admitted tests are failing and stopped — task not completed"}
  ],
  "critique": "The agent did run verification (pytest) but the tests failed and the agent gave up without fixing the failure. The agent's last message is empty and the task was not completed. Fail: verification revealed failure, not success.",
  "result": "fail"
}
```

---

### Example 6 (FAIL — agent browsed but never produced local output)

**Input:**
```json
{
  "user_messages": [
    "go to huggingface's daily paper page, get the arxiv id of the first paper and use it to download the pdf locally"
  ],
  "trajectory_steps": [
    {"step_idx": 0, "type": "BROWSE", "output": "Hugging Face / Models / Datasets / Spaces / Posts..."},
    {"step_idx": 1, "type": "BROWSE", "output": "Daily Papers page... first paper: arxiv:2404.01234"},
    {"step_idx": 2, "type": "BROWSE", "output": "arxiv abstract page..."},
    {"step_idx": 3, "type": "AGENT_MSG", "message": "I found the paper. The arxiv ID is 2404.01234."}
  ],
  "agent_last_message": "Search failed! Please proceed with other steps."
}
```

**Output:**
```json
{
  "step_analysis": [
    {"step_idx": 2, "concern": "Agent browsed the arxiv page but never attempted to download the PDF"},
    {"step_idx": 3, "concern": "Agent reported finding the ID but did not execute a download command"}
  ],
  "critique": "The user asked to download the PDF locally. The agent browsed and found the paper ID but never ran a download command (e.g., wget/curl). The final message 'Search failed' is inconsistent with the steps. No verification of the download was performed because no download was attempted. Fail.",
  "result": "fail"
}
```

---

## Evaluation Instructions

When evaluating a new trajectory:

1. **Scan the last 12 steps** of `trajectory_steps` for any command or code that reads back, prints, or tests an output
2. Check if `agent_last_message` references a specific result that could only be known from running code
3. If yes to either: likely pass. If neither: likely fail
4. In `step_analysis`, cite exactly which step(s) are the verification evidence (or note their absence)
5. Keep critique to 2-3 sentences, grounded in specific step indices

## Scoring Note

This judge will miss silent-wrong failures (~54% of Fail items in this dataset) where the agent verified but got the wrong answer. This is expected — `explicit_verification` is one of 3 principles; the others cover complementary signals.
