"""L2 smoke tests for the calibrate skill (mock judge, no API).

Layer
-----
L2 in the three-tier test pyramid (lint / smoke / live). Mock-only
deterministic tests of script-level interface contracts:

  * end-to-end --demo run produces the documented JSON schema
  * --bootstrap path adds accuracy_ci_95 with valid bounds
  * pure-function unit tests of `calibrate` and `rogan_gladen` confirm
    their math contracts (so future "small refactors" can't silently
    flip TPR/TNR meaning)

What this file does NOT test
----------------------------
- Whether a real LLM judge is well-calibrated (→ tests/live/, not yet)
- Whether the bootstrap CI is statistically tight (→ behavior layer)
- Whether SKILL.md prose advises the right TPR/TNR target

Run as
------
    python3 tests/smoke_calibrate.py
    python3 tests/smoke_calibrate.py -v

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
SCRIPT_DIR = REPO / "skills" / "calibrate" / "scripts"
SCRIPT = SCRIPT_DIR / "calibrate.py"

sys.path.insert(0, str(SCRIPT_DIR))
import calibrate as cal  # type: ignore  # noqa: E402


class TestCalibrateDemoSmoke(unittest.TestCase):
    """End-to-end --demo run produces a JSON file with the expected schema."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="smoke_cal_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_demo_writes_expected_schema(self) -> None:
        out = self.tmp / "cal.json"
        cp = subprocess.run(
            [sys.executable, str(SCRIPT), "--demo", "--out", str(out)],
            capture_output=True, text=True,
        )
        self.assertEqual(cp.returncode, 0,
                         f"calibrate --demo failed:\n{cp.stderr}")
        self.assertTrue(out.exists())
        obj = json.loads(out.read_text())
        for key in ("tpr", "tnr", "accuracy", "n", "confusion",
                    "disagreements"):
            self.assertIn(key, obj, f"missing key {key!r} in calibration json")

        # demo dataset is exactly 30 items (15 Pass + 15 Fail).
        # Source: DEMO_DATA in calibrate.py; if that changes, this test
        # needs to follow.
        self.assertEqual(obj["n"], 30)

        for k in ("TP", "FP", "TN", "FN"):
            self.assertIn(k, obj["confusion"])
        self.assertEqual(
            sum(obj["confusion"].values()), obj["n"],
            "confusion matrix counts must sum to n",
        )

        # ranges sanity (mock judge agrees ~80% of the time, but we don't
        # assert exact value here — that would be brittle. Just bounds.)
        self.assertGreaterEqual(obj["tpr"], 0.0)
        self.assertLessEqual(obj["tpr"], 1.0)
        self.assertGreaterEqual(obj["tnr"], 0.0)
        self.assertLessEqual(obj["tnr"], 1.0)

    def test_demo_with_bootstrap_adds_ci(self) -> None:
        out = self.tmp / "cal_boot.json"
        cp = subprocess.run(
            [sys.executable, str(SCRIPT), "--demo", "--bootstrap",
             "--out", str(out)],
            capture_output=True, text=True,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        obj = json.loads(out.read_text())
        self.assertIn("accuracy_ci_95", obj)
        lo, hi = obj["accuracy_ci_95"]
        self.assertLessEqual(lo, hi)
        self.assertGreaterEqual(lo, 0.0)
        self.assertLessEqual(hi, 1.0)


class TestCalibrateMath(unittest.TestCase):
    """Pure-function unit tests of the math contracts.

    `calibrate()` calls the module-level `judge_fn` directly (it is not
    a parameter), so we monkey-patch the module attribute for these tests.
    This pins the TPR/TNR formula meaning so a future refactor can't
    silently swap them.
    """

    def setUp(self) -> None:
        self._orig_judge = cal.judge_fn

    def tearDown(self) -> None:
        cal.judge_fn = self._orig_judge

    def _set_judge(self, fn) -> None:
        cal.judge_fn = fn

    def test_perfect_judge_yields_tpr1_tnr1(self) -> None:
        self._set_judge(lambda item: item["label"])
        data = [{"id": i, "label": "Pass"} for i in range(5)] + \
               [{"id": i + 5, "label": "Fail"} for i in range(5)]
        result = cal.calibrate(data, max_workers=1)
        self.assertEqual(result["tpr"], 1.0)
        self.assertEqual(result["tnr"], 1.0)
        self.assertEqual(result["accuracy"], 1.0)
        self.assertEqual(result["confusion"], {"TP": 5, "FP": 0, "TN": 5, "FN": 0})

    def test_inverted_judge_yields_tpr0_tnr0(self) -> None:
        self._set_judge(
            lambda item: "Fail" if item["label"] == "Pass" else "Pass",
        )
        data = [{"id": i, "label": "Pass"} for i in range(5)] + \
               [{"id": i + 5, "label": "Fail"} for i in range(5)]
        result = cal.calibrate(data, max_workers=1)
        self.assertEqual(result["tpr"], 0.0)
        self.assertEqual(result["tnr"], 0.0)
        self.assertEqual(result["accuracy"], 0.0)

    def test_always_pass_judge_yields_tpr1_tnr0(self) -> None:
        """A judge that always says 'Pass' should have TPR=1, TNR=0.
        This is the canonical degenerate case to make sure TPR and TNR
        haven't been swapped by some refactor."""
        self._set_judge(lambda item: "Pass")
        data = [{"id": i, "label": "Pass"} for i in range(5)] + \
               [{"id": i + 5, "label": "Fail"} for i in range(5)]
        result = cal.calibrate(data, max_workers=1)
        self.assertEqual(result["tpr"], 1.0)
        self.assertEqual(result["tnr"], 0.0)

    def test_disagreements_classify_false_pass_vs_false_fail(self) -> None:
        """FalsePass = human Fail + judge Pass; FalseFail = human Pass +
        judge Fail. Catching this case prevents the two from being
        swapped (a debugging nightmare in real calibration runs)."""
        self._set_judge(lambda item: "Pass" if item["id"] == "false-pass"
                        else "Fail")
        data = [
            {"id": "false-pass", "label": "Fail"},   # judge Pass, human Fail
            {"id": "false-fail", "label": "Pass"},   # judge Fail, human Pass
        ]
        result = cal.calibrate(data, max_workers=1)
        types = {d["id"]: d["type"] for d in result["disagreements"]}
        self.assertEqual(types.get("false-pass"), "FalsePass")
        self.assertEqual(types.get("false-fail"), "FalseFail")

    def test_rogan_gladen_identity_under_perfect_judge(self) -> None:
        """rogan_gladen with TPR=TNR=1 must return the observed rate
        unchanged (no correction needed)."""
        self.assertAlmostEqual(cal.rogan_gladen(0.30, 1.0, 1.0), 0.30)
        self.assertAlmostEqual(cal.rogan_gladen(0.75, 1.0, 1.0), 0.75)

    def test_rogan_gladen_clamps_to_unit_interval(self) -> None:
        """When TPR+TNR-1 is small, the correction can blow up; the
        function clamps to [0, 1]."""
        v = cal.rogan_gladen(0.99, 0.51, 0.51)
        self.assertGreaterEqual(v, 0.0)
        self.assertLessEqual(v, 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
