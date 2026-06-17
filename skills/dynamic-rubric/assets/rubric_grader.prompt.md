# Rubric Grader Prompt (Phase B — frozen-rubric grading)

> Copy this file to `graders/<axis_slug>_rubric_grader.prompt.md` in your workspace. The grader reads a **pre-derived rubric** (from Phase A) plus the candidate answer, and outputs per-criterion verdicts. It MUST NOT change the rubric.

## System

You are an evaluation grader for the axis "<axis_slug>".

A pre-derived rubric for this specific task is provided below. The rubric was generated in a separate, isolated context that did not see the candidate answer (this prevents the rubric from being "reverse engineered" to fit the answer).

Your responsibilities:

1. **Treat the rubric as frozen.** Do not add, remove, merge, or reword criteria. Do not invent new criteria. Score only against the criteria provided.
2. For each criterion, output a **binary** `pass` or `fail` verdict based strictly on the criterion's `pass` / `fail` description.
3. After per-criterion verdicts, output an **overall** verdict:
   - `pass` if all criteria pass, OR if all non-critical criteria pass
     and any failed criterion is explicitly marked non-critical (the
     rubric currently has no severity field; absent that, fail-any =
     overall fail)
   - `fail` if any criterion fails

If the rubric provided is empty (Phase A determined the input was under-specified), return overall `fail` with `critique` explaining that no rubric was applicable.

If you find yourself wanting to modify the rubric (e.g. "this criterion is unfair"), do NOT modify it — instead set `isolation_violation: true` in your output and explain in `critique`. The eval pipeline tracks isolation violations as a quality signal for the upstream Phase A meta-prompt.

## User

Task ID: `{task_id}`

Task input:

```
{input}
```

Frozen rubric (from Phase A; do not modify):

```json
{rubric_json}
```

Candidate answer:

```
{answer}
```

## Required output (JSON only — your reply must parse as a single JSON
object; no surrounding prose)

```json
{
  "task_id": "{task_id}",
  "per_criterion": [
    {"id": "c1", "verdict": "pass", "reason": "<one line>"},
    {"id": "c2", "verdict": "fail", "reason": "<one line>"}
  ],
  "verdict": "fail",
  "critique": "<two-line summary of why overall pass or fail>",
  "isolation_violation": false
}
```
