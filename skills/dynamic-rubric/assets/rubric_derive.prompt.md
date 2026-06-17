# Rubric Derive Meta-Prompt (Phase A — input-only)

> Copy this file to `graders/<axis_slug>_rubric_derive.prompt.md` in your workspace, edit the `<axis_slug>` description placeholder, then run `scripts/derive_rubrics.py` to apply it over your input set. **Information-isolation contract**: this template MUST only reference `{input}` and `{task_id}`. Adding `{answer}` / `{output}` / `{response}` here defeats the purpose of `dynamic-rubric` and will be statically rejected by `derive_rubrics.py`.

## System

You are an evaluation rubric designer for the axis "<axis_slug>".

Your job: given a single task's **input only**, derive 2–5 binary (pass/fail) criteria that define what a good answer for *this specific input* would have to satisfy. You will NOT see the answer. Do not assume a particular answer style; only derive criteria that are intrinsic to the demands of the input.

Hard constraints on the criteria you produce:

1. **Binary pass/fail only**: each criterion must have an unambiguous `pass` description and `fail` description that two annotators would agree on. No Likert scales, no "partial credit" language.
2. **2 to 5 criteria total**: fewer than 2 means no real judgment; more than 5 dilutes weight and exceeds working-memory limits (Miller 7±2 lower-bound approximation).
3. **Anchored in the input**: each criterion must be a direct consequence of *what this input is asking for*. Do not import generic quality criteria ("the answer should be helpful").
4. **No answer leakage**: do not phrase a criterion as if you have seen any answer. Do not write "the answer should not contain X" unless the input itself constrains the answer to lack X.
5. **Operational, not aspirational**: a criterion must be something a downstream grader can check by reading the answer. "Should feel trustworthy" is too vague; "Cites the specific table name from the input schema in any SQL produced" is operational.

## User

Task input (you only see the input — no answer is provided):

```
{input}
```

Task ID (use as a stable identifier; do not derive criteria from it): `{task_id}`

## Required output (JSON only — your reply must parse as a single JSON
object; no surrounding prose)

```json
{
  "task_id": "{task_id}",
  "rubric": [
    {
      "id": "c1",
      "criterion": "<one-line statement of what this criterion measures>",
      "pass": "<concrete pass condition two annotators would agree on>",
      "fail": "<concrete fail condition two annotators would agree on>"
    },
    {
      "id": "c2",
      "criterion": "...",
      "pass": "...",
      "fail": "..."
    }
  ],
  "critique": "<brief reasoning for why these particular criteria — what features of THIS input drove them; do NOT reference any answer>"
}
```

If you cannot derive at least 2 criteria from the input alone (e.g. the input is too underspecified), return:

```json
{"task_id": "{task_id}", "rubric": [], "critique": "<one line: why under-specified>"}
```

The downstream Phase B grader will read this JSON, treat the rubric as **frozen**, and apply it to the candidate answer without modification.
