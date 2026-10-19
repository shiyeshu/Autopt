"""Report identities must survive resume without merging different tasks."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config import config
from report_store import list_report_groups


class ReportStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def report(self, stem, timestamp, formats=("md", "html")):
        for suffix in formats:
            path = self.root / f"{stem}.{suffix}"
            path.write_text("fixture", encoding="utf-8")
            os.utime(path, (timestamp, timestamp))

    def test_resume_snapshots_group_by_task_and_preview_latest_pair(self):
        self.report("autopt_20261017_100000_https_example.test_task70_e3", 10)
        latest = "autopt_20261017_110000_https_example.test_task70_e8"
        self.report(latest, 20)
        reports = list_report_groups(self.root)
        self.assertEqual(1, len(reports))
        self.assertEqual("task-70", reports[0]["group"])
        self.assertEqual("https_example.test", reports[0]["target"])
        self.assertEqual(latest + ".md", reports[0]["md"])
        self.assertEqual(latest + ".html", reports[0]["html"])
        self.assertEqual(4, len(reports[0]["files"]))

    def test_same_second_different_tasks_and_special_reports_are_distinct(self):
        for stem in ("autopt_20261017_100000_example.test_task1", "autopt_20261017_100000_example.test_task2",
                     "special_one_20261017_100000_example.test", "special_two_20261017_100000_example.test"):
            self.report(stem, 10)
        self.assertEqual(4, len(list_report_groups(self.root)))

    def test_incomplete_latest_snapshot_does_not_export_older_other_format(self):
        self.report("autopt_20261017_100000_example_task1_e1", 10)
        self.report("autopt_20261017_110000_example_task1_e2", 20, ("md",))
        self.assertIsNone(list_report_groups(self.root)[0]["html"])

    def test_task_paths_reuse_previous_file_within_configured_report_directory(self):
        old = self.root / "autopt_20261017_100000_example_task70_e3.md"
        with patch.object(config, "REPORTS_DIR", str(self.root)), patch("database.get_task", return_value={
                "report_json": json.dumps({"md": str(old)})}):
            self.assertEqual((str(old), str(old.with_suffix('.html'))), config.get_task_report_paths("https://example.test", 70))

    def test_report_directory_isolation_and_reject_foreign_previous_path(self):
        with patch.object(config, "REPORTS_DIR", str(self.root)), patch("database.get_task", return_value={
                "report_json": json.dumps({"md": str(self.root.parent / "foreign.md")})}):
            md, html = config.get_task_report_paths("https://example.test", 71)
        self.assertEqual(self.root, Path(md).parent)
        self.assertTrue(Path(md).stem.endswith("_task71"))
        self.assertEqual(Path(md).with_suffix('.html'), Path(html))
