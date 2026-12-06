"""CLI smoke tests: the documented one-command path must actually work."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "run.py"


def run_cli(*args: str, timeout: int = 240) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(RUN), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


class TestCli(unittest.TestCase):
    def test_full_run_writes_artefacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_cli("run", "--bonds", "30", "--skip-bench", "--out", tmp)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS  determinism/repeat-run", result.stdout)
            report = Path(tmp) / "report.html"
            results = Path(tmp) / "results.json"
            self.assertTrue(report.is_file())
            self.assertTrue(results.is_file())
            html = report.read_text(encoding="utf-8")
            self.assertIn("High-Precision Bond Pricing Engine", html)
            payload = json.loads(results.read_text(encoding="utf-8"))
            self.assertEqual(payload["problem"], 1)
            self.assertEqual(payload["batch"]["count"], 30)

    def test_verify_exit_code(self):
        result = run_cli("verify", "--bonds", "25", "--sample", "15")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("all invariants hold", result.stdout)

    def test_price_and_demand_and_curve(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "prices.json"
            result = run_cli("price", "--bonds", "8", "--out", str(out))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(out.read_text())["batch"]["count"], 8)

        demand = run_cli("demand", "--elasticity", "2.5", "--offered", "4000000")
        self.assertEqual(demand.returncode, 0, demand.stderr)
        self.assertIn("impact_bp", demand.stdout)

        curve = run_cli("curve", "--bonds", "1")
        self.assertEqual(curve.returncode, 0, curve.stderr)
        self.assertIn("INR-SOV-ZERO", curve.stdout)

    def test_synth_writes_a_loadable_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.json"
            result = run_cli("synth", "--bonds", "6", "--out", str(path))
            self.assertEqual(result.returncode, 0, result.stderr)
            priced = run_cli("price", "--input", str(path), "--out", str(Path(tmp) / "out.json"))
            self.assertEqual(priced.returncode, 0, priced.stderr)

    def test_missing_input_file_is_a_clean_error(self):
        result = run_cli("price", "--input", "does-not-exist.json", "--out", "ignored.json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("file not found", result.stderr)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
