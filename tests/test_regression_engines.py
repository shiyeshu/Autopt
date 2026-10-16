import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from regression_engines import continuous, legacy
from regression_runner import compare_suites, main


class RegressionEngineTests(unittest.TestCase):
    def test_cli_writes_report_and_returns_failure_exit_code(self):
        result = {"metrics": {"legacy": {"failed": 1}}, "reports": {}, "deltas": {}}
        with tempfile.TemporaryDirectory(prefix="autopt-cli-") as tmp:
            output = Path(tmp) / "nested" / "report.json"
            with patch("regression_runner.compare_suites", return_value=result), patch("builtins.print"):
                self.assertEqual(1, main(["--offline", "--output", str(output)]))
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual("deterministic_integration", saved["mode"])
            self.assertEqual(1, saved["metrics"]["legacy"]["failed"])

    def test_real_engine_routes_execute_all_fixtures(self):
        report = compare_suites(runners={"legacy": legacy, "continuous": continuous})
        for metrics in report["metrics"].values():
            self.assertEqual(5, metrics["passed"])
            self.assertEqual(0, metrics["failed"])
        for row in report["reports"]["legacy"]:
            self.assertEqual(["STRATEGIST", "DEPUTY", "OPERATOR", "INSPECTOR"], row["roles"])
            self.assertEqual(1, row["evidence_events"])
        for row in report["reports"]["continuous"]:
            self.assertEqual(["MAIN", "MAIN"], row["roles"])
            self.assertEqual(1, row["actions"])
            self.assertEqual(1, row["decision_events"])


if __name__ == "__main__":
    unittest.main()
