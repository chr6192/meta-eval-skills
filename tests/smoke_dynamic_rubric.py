"""L2 smoke tests for the dynamic-rubric skill (mock LLM, no API).

Layer
-----
L2 in the three-tier test pyramid (lint / smoke / live). Mock-only
deterministic tests of script-level interface contracts:

  * end-to-end --demo run produces the documented three artifacts
  * strict-isolation guard rejects derive prompts containing
    ``answer`` / ``output`` / ``response`` field names (negative test)
  * ``task_id_for`` honours its documented contract
    (item['id'] || sha256(input)[:12])
  * rubric schema validator enforces 2..5 cognitive bounds

What this file does NOT test
----------------------------
- Whether a real LLM produces high-quality rubrics (→ tests/live/)
- Whether SKILL.md prose is well-written (→ human review + lint)
- Whether dynamic-rubric integrates correctly with calibrate skill
  (→ cross-skill integration test, not yet existing)

Run as
------
    python3 tests/smoke_dynamic_rubric.py            # standard
    python3 tests/smoke_dynamic_rubric.py -v         # verbose

Zero external deps (stdlib + unittest), to match the rest of tests/.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT_DIR = REPO / "skills" / "dynamic-rubric" / "scripts"
SCRIPT = SCRIPT_DIR / "derive_rubrics.py"

# Import the script as a module so we can unit-test the pure functions
# (task_id_for, validate_rubric_schema, static_isolation_check) without
# spawning a subprocess for each call.
sys.path.insert(0, str(SCRIPT_DIR))
import derive_rubrics  # type: ignore  # noqa: E402


class TestDeriveDemoSmoke(unittest.TestCase):
    """End-to-end --demo run: script must produce all three artifacts."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="smoke_dyn_demo_"))
        self.run_dir = self.tmp / "run"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_demo_runs_and_writes_three_artifacts(self) -> None:
        cp = subprocess.run(
            [sys.executable, str(SCRIPT), "--demo",
             "--run-dir", str(self.run_dir)],
            capture_output=True, text=True,
        )
        self.assertEqual(cp.returncode, 0,
                         f"derive_rubrics --demo failed:\n{cp.stderr}")

        index_path = self.run_dir / "rubrics-index.jsonl"
        meta_path = self.run_dir / "derive-meta.json"
        rubrics_dir = self.run_dir / "rubrics"

        self.assertTrue(index_path.exists(), "rubrics-index.jsonl missing")
        self.assertTrue(meta_path.exists(), "derive-meta.json missing")
        self.assertTrue(rubrics_dir.is_dir(), "rubrics/ directory missing")

        rows = [
            json.loads(line)
            for line in index_path.read_text().splitlines()
            if line.strip()
        ]
        self.assertEqual(len(rows), 3, "demo set has 3 items")
        per_task_files = sorted(rubrics_dir.glob("*.json"))
        self.assertEqual(len(per_task_files), 3,
                         "one rubric file per task expected")

        meta = json.loads(meta_path.read_text())
        self.assertEqual(meta["isolation_mode"], "strict")
        self.assertEqual(meta["n_ok"], 3)
        self.assertEqual(meta["n_schema_fail"], 0)
        self.assertEqual(meta["n_isolation_violation"], 0)
        self.assertIn("derive_prompt_hash", meta)
        self.assertIn("task_id_strategy", meta)

    def test_per_task_file_matches_index_row(self) -> None:
        """Three-fold binding consistency: per-task file == index row."""
        cp = subprocess.run(
            [sys.executable, str(SCRIPT), "--demo",
             "--run-dir", str(self.run_dir)],
            capture_output=True, text=True,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)

        index_rows = {
            json.loads(line)["task_id"]: json.loads(line)
            for line in (self.run_dir / "rubrics-index.jsonl")
            .read_text().splitlines()
            if line.strip()
        }
        for task_id, row in index_rows.items():
            file_obj = json.loads(
                (self.run_dir / "rubrics" / f"{task_id}.json").read_text()
            )
            self.assertEqual(row["rubric_hash"], file_obj["rubric_hash"],
                             f"hash mismatch between index and file for "
                             f"task_id={task_id}")
            self.assertEqual(row["rubric"], file_obj["rubric"])


class TestStrictIsolationNegative(unittest.TestCase):
    """Strict-isolation guard MUST reject derive prompts that leak answer.

    These are the most important regression tests in this file: if anyone
    weakens FORBIDDEN_FIELDS, removes the static scan, or moves the
    isolation check after LLM client construction, these tests catch it
    immediately.
    """

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="smoke_dyn_iso_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, prompt_text: str, isolation_mode: str = "strict"):
        prompt_path = self.tmp / "derive.prompt.md"
        prompt_path.write_text(prompt_text, encoding="utf-8")
        inputs_path = self.tmp / "inputs.jsonl"
        inputs_path.write_text(
            '{"id":"x","input":"hello"}\n', encoding="utf-8",
        )
        return subprocess.run(
            [sys.executable, str(SCRIPT),
             "--inputs", str(inputs_path),
             "--derive-prompt", str(prompt_path),
             "--isolation-mode", isolation_mode,
             "--run-dir", str(self.tmp / "out")],
            capture_output=True, text=True,
        )

    def test_rejects_answer_placeholder(self) -> None:
        cp = self._run("derive criteria from {input} given {answer}")
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.assertIn("REFUSING TO RUN", cp.stderr)
        self.assertIn("answer", cp.stderr.lower())

    def test_rejects_output_placeholder(self) -> None:
        cp = self._run("input: {input}\noutput: {output}")
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.assertIn("REFUSING TO RUN", cp.stderr)

    def test_rejects_response_placeholder(self) -> None:
        cp = self._run("here is {input}; consider {response}")
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.assertIn("REFUSING TO RUN", cp.stderr)

    def test_rejects_field_key_form(self) -> None:
        """The 'answer:' key (not the {answer} placeholder) must also fail."""
        cp = self._run("input: {input}\nanswer: <inline>")
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.assertIn("REFUSING TO RUN", cp.stderr)

    def test_clean_prompt_passes_isolation_check(self) -> None:
        """A prompt that only references {input}/{task_id} must NOT be
        rejected at isolation time. (It will fail later because there is
        no real LLM wired in this test, but exit code must be != 2.)"""
        cp = self._run("derive criteria from {input} (task {task_id})")
        self.assertNotEqual(cp.returncode, 2, cp.stderr)
        self.assertNotIn("REFUSING TO RUN", cp.stderr)

    def test_joint_cot_mode_bypasses_isolation(self) -> None:
        """Explicit opt-out: --isolation-mode joint-cot must NOT trigger
        the static scan. (Will fail later for lack of LLM client.)"""
        cp = self._run("input: {input}\nanswer: {answer}",
                       isolation_mode="joint-cot")
        self.assertNotEqual(cp.returncode, 2, cp.stderr)
        self.assertNotIn("REFUSING TO RUN", cp.stderr)


class TestTaskIdStability(unittest.TestCase):
    """task_id_for is the contract behind task↔rubric three-fold binding.

    If this contract drifts, every rubric ever derived loses its addressing
    handle. These tests pin the documented behaviour.
    """

    def test_explicit_id_wins(self) -> None:
        tid = derive_rubrics.task_id_for({"id": "human-id-42", "input": "x"})
        self.assertEqual(tid, "human-id-42")

    def test_sha256_fallback_is_deterministic(self) -> None:
        a = derive_rubrics.task_id_for({"input": "hello world"})
        b = derive_rubrics.task_id_for({"input": "hello world"})
        self.assertEqual(a, b)
        self.assertEqual(len(a), 12)
        # hex digits only
        self.assertTrue(all(c in "0123456789abcdef" for c in a),
                        f"task_id should be lowercase hex, got {a!r}")

    def test_distinct_inputs_produce_distinct_ids(self) -> None:
        a = derive_rubrics.task_id_for({"input": "alpha"})
        b = derive_rubrics.task_id_for({"input": "beta"})
        self.assertNotEqual(a, b)

    def test_empty_input_still_yields_a_stable_id(self) -> None:
        a = derive_rubrics.task_id_for({"input": ""})
        b = derive_rubrics.task_id_for({"input": ""})
        self.assertEqual(a, b)
        self.assertEqual(len(a), 12)


class TestRubricSchemaBounds(unittest.TestCase):
    """Schema validator enforces the cognitive_constraint bounds (2..5).

    Source for the bounds: Miller 7±2 lower-bound approximation; ≥6
    criteria dilute weight; <2 criteria == no real judgment.
    """

    @staticmethod
    def _rubric(n: int) -> dict:
        return {
            "task_id": "t",
            "rubric": [
                {
                    "id": f"c{i}",
                    "criterion": "x",
                    "pass": "y",
                    "fail": "z",
                }
                for i in range(n)
            ],
        }

    def test_two_criteria_accepted(self) -> None:
        ok, _ = derive_rubrics.validate_rubric_schema(self._rubric(2))
        self.assertTrue(ok)

    def test_five_criteria_accepted(self) -> None:
        ok, _ = derive_rubrics.validate_rubric_schema(self._rubric(5))
        self.assertTrue(ok)

    def test_one_criterion_rejected(self) -> None:
        ok, msg = derive_rubrics.validate_rubric_schema(self._rubric(1))
        self.assertFalse(ok)
        self.assertIn("out of bounds", msg)

    def test_six_criteria_rejected(self) -> None:
        ok, msg = derive_rubrics.validate_rubric_schema(self._rubric(6))
        self.assertFalse(ok)
        # Reason must reference the cognitive constraint source
        self.assertIn("Miller", msg)

    def test_empty_rubric_accepted_as_underspecified(self) -> None:
        """Empty rubric is a documented under-specified path, not an error."""
        ok, msg = derive_rubrics.validate_rubric_schema(
            {"task_id": "t", "rubric": []},
        )
        self.assertTrue(ok)
        self.assertIn("under-specified", msg)

    def test_missing_task_id_rejected(self) -> None:
        ok, _ = derive_rubrics.validate_rubric_schema({"rubric": []})
        self.assertFalse(ok)

    def test_criterion_missing_pass_field_rejected(self) -> None:
        bad = {
            "task_id": "t",
            "rubric": [
                {"id": "c1", "criterion": "x", "pass": "y", "fail": "z"},
                {"id": "c2", "criterion": "x", "fail": "z"},  # missing 'pass'
            ],
        }
        ok, msg = derive_rubrics.validate_rubric_schema(bad)
        self.assertFalse(ok)
        self.assertIn("pass", msg)


class TestStaticIsolationCheckUnit(unittest.TestCase):
    """Unit-level: static_isolation_check function returns expected verdicts."""

    def test_clean_prompt_returns_empty(self) -> None:
        v = derive_rubrics.static_isolation_check(
            "Use only {input} and {task_id}; nothing else.",
        )
        self.assertEqual(v, [])

    def test_each_forbidden_placeholder_caught(self) -> None:
        for field in ("answer", "output", "response", "completion",
                      "model_output"):
            v = derive_rubrics.static_isolation_check(
                "input: {input}\n" + field + ": {" + field + "}",
            )
            self.assertTrue(v, f"forbidden field {field!r} not caught")

    def test_field_in_unrelated_word_not_caught(self) -> None:
        """'answering machine' or 'output a json' should NOT trip the
        check (heuristic intentionally narrow: placeholder or key form)."""
        v = derive_rubrics.static_isolation_check(
            "Please answer with a json that {input} requires.",
        )
        # 'answer' appears as a verb but neither {answer} nor 'answer:' key
        self.assertEqual(v, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
