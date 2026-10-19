import tempfile
import unittest
import sys
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import database
import task_logging
import tool_capabilities
import shadow_review


class EventStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="autopt-events-")
        self.old_db = database.DB_PATH
        database.DB_PATH = Path(self.tmp.name) / "test.db"
        database.init_db()
        self.project_id = database.create_project("phase1-project")
        self.task_id = database.create_task(self.project_id, "phase1-task", "fixture")
        self.work_dir = Path(self.tmp.name) / "work"
        self.work_dir.mkdir()
        task_logging.set_task_context(task_id=self.task_id, work_dir=str(self.work_dir))

    def tearDown(self):
        task_logging.set_task_context()
        database.DB_PATH = self.old_db
        self.tmp.cleanup()

    def _run_shadow(self, content, tokens, budget=10):
        event = database.append_mission_event(self.task_id, "test", payload={"status": "success"})
        review = database.create_shadow_review(self.task_id, 0, event["cursor"],
                                               {"policy": {"max_shadow_tokens": budget}})
        response = SimpleNamespace(content=content, usage_metadata={"total_tokens": tokens})
        model = SimpleNamespace(invoke=lambda messages: response)
        self.shadow_logs = []
        fake_agents = SimpleNamespace(create_llm=lambda *args, **kw: model, write_ui_log=self.shadow_logs.append)
        with patch.dict(sys.modules, {"agents": fake_agents}):
            thread = shadow_review.run_review_async(review)
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        return database.get_shadow_review(review["review_id"])

    def test_shadow_outputs_and_failure_reasons_are_published_and_default_has_no_token_cap(self):
        self.assertIsNone(shadow_review.ReviewPolicy().max_shadow_tokens)
        first = self._run_shadow('```json\n{"items":[{"claim":"检查业务认证", "suggested_check":{"intent":"对照未登录响应"}}]}\n```', 40000, budget=None)
        self.assertEqual('completed', first['status'])
        self.assertIn('检查业务认证', '\n'.join(self.shadow_logs))
        self.assertIn('审查完成', '\n'.join(self.shadow_logs))
        failed = self._run_shadow('invalid', 1, budget=None)
        self.assertEqual('failed', failed['status'])
        self.assertIn('审查失败', '\n'.join(self.shadow_logs))

    def test_shadow_task_budget_includes_all_calls(self):
        first = self._run_shadow('{"items":[]}', 6)
        self.assertEqual("completed", first["status"])
        second = self._run_shadow('{"items":[]}', 5)
        self.assertEqual("failed", second["status"])
        self.assertEqual("shadow_budget_exhausted", second["output"]["reason"])
        self.assertEqual(11, database.shadow_token_usage(self.task_id))
        self.assertIsNone(shadow_review.schedule_if_needed(
            self.task_id, shadow_review.ReviewPolicy(max_shadow_tokens=10), force=True))

    def test_shadow_parse_failure_still_accounts_for_tokens(self):
        review = self._run_shadow('invalid json', 4)
        self.assertEqual("failed", review["status"])
        self.assertEqual(4, review["shadow_tokens"])

    def test_late_shadow_usage_does_not_reopen_expired_review(self):
        event = database.append_mission_event(self.task_id, "test", payload={})
        review = database.create_shadow_review(self.task_id, 0, event["cursor"], {})
        def invoke(messages):
            database.update_shadow_review(review["review_id"], "expired", {"reason": "snapshot_stale"})
            return SimpleNamespace(content='{"items":[]}', usage_metadata={"total_tokens": 7})
        fake_agents = SimpleNamespace(create_llm=lambda *args, **kw: SimpleNamespace(invoke=invoke), write_ui_log=lambda message: None)
        with patch.dict(sys.modules, {"agents": fake_agents}):
            thread = shadow_review.run_review_async(review)
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        saved = database.get_shadow_review(review["review_id"])
        self.assertEqual("expired", saved["status"])
        self.assertEqual(7, saved["shadow_tokens"])
        self.assertEqual(7, database.shadow_token_usage(self.task_id))

    def test_events_are_append_only_and_multi_consumer(self):
        first = database.append_mission_event(
            self.task_id, "observation", actor="main", payload={"n": 1}
        )
        second = database.append_mission_event(
            self.task_id, "test", actor="main", payload={"n": 2}
        )
        self.assertEqual([1, 2], [e["cursor"] for e in database.list_mission_events(self.task_id)])
        self.assertEqual([second["event_id"]], [
            e["event_id"] for e in database.list_mission_events(self.task_id, after_cursor=1)
        ])
        # Reading does not remove events for another consumer.
        self.assertEqual(2, len(database.list_mission_events(self.task_id)))

    def test_execution_result_writes_metadata_and_artifacts(self):
        action = database.create_action(self.task_id, "fixture command", {})
        task_logging.set_active_action(action["action_id"])
        event = task_logging.record_execution_result(
            "fixture-command", "nonzero", 2, "stdout", "stderr", 0.25
        )
        self.assertIsNotNone(event)
        row = database.get_mission_event(self.task_id, event["event_id"])
        self.assertEqual("nonzero", row["payload"]["status"])
        self.assertEqual(2, row["payload"]["exit_code"])
        self.assertEqual(action["action_id"], row["parent_action_id"])
        self.assertTrue((self.work_dir / "artifacts").is_dir())
        self.assertEqual(1, len(list((self.work_dir / "artifacts").glob("*.stdout.txt"))))
        task_logging.set_active_action(None)

    def test_tool_capability_requires_adaptation_before_ready(self):
        tool = self.work_dir / "fixture_tool.exe"
        tool.write_text("fixture-v1", encoding="utf-8")
        profile = tool_capabilities.inspect_tool("fixture_tool", search_roots=[str(self.work_dir)])
        self.assertEqual("unknown", profile["status"])
        result = tool_capabilities.ensure_capability(
            "fixture_tool", "read-only fixture probe", task_id=self.task_id,
            search_roots=[str(self.work_dir)],
        )
        self.assertEqual("adapting", result["status"])
        ready = tool_capabilities.mark_ready(
            "fixture_tool", profile["fingerprint"], profile["entrypoint"],
            {"purpose": ["fixture"], "output": {"formats": ["text"]}},
        )
        self.assertEqual("ready", ready["status"])
        cached = tool_capabilities.ensure_capability(
            "fixture_tool", "read-only fixture probe", task_id=self.task_id,
            search_roots=[str(self.work_dir)],
        )
        self.assertEqual("ready", cached["status"])

    def test_shadow_batches_are_cursored_and_stale_reviews_expire(self):
        for n in range(3):
            database.append_mission_event(
                self.task_id, "test", actor="main",
                payload={"tool_id": "fixture", "command": f"probe --n {n}"},
            )
        review = shadow_review.schedule_if_needed(
            self.task_id, shadow_review.ReviewPolicy(min_test_events=3, min_interval_seconds=0)
        )
        self.assertIsNotNone(review)
        self.assertEqual(0, review["from_cursor"])
        self.assertEqual(3, review["to_cursor"])
        # The scheduler will not create a second batch while the first is queued.
        self.assertIsNone(shadow_review.schedule_if_needed(self.task_id))
        database.update_shadow_review(review["review_id"], "running", {})
        self.assertEqual(1, shadow_review.expire_stale_reviews(self.task_id, 20, 10))
        self.assertEqual("expired", database.list_shadow_reviews(self.task_id, limit=1)[0]["status"])

    def test_shadow_scheduler_honors_minimum_interval_after_completion(self):
        database.append_mission_event(self.task_id, "test", actor="main", payload={"n": 1})
        review = shadow_review.schedule_if_needed(
            self.task_id, shadow_review.ReviewPolicy(min_test_events=1, min_interval_seconds=60)
        )
        self.assertIsNotNone(review)
        database.update_shadow_review(review["review_id"], "completed", {})
        database.append_mission_event(self.task_id, "test", actor="main", payload={"n": 2})
        self.assertIsNone(shadow_review.schedule_if_needed(
            self.task_id, shadow_review.ReviewPolicy(min_test_events=1, min_interval_seconds=60)
        ))

    def test_shadow_completion_cannot_overwrite_stale_or_terminal_review(self):
        database.append_mission_event(self.task_id, "test", actor="main", payload={"n": 1})
        review = shadow_review.schedule_if_needed(
            self.task_id, shadow_review.ReviewPolicy(min_test_events=1, min_interval_seconds=0, max_staleness_events=0)
        )
        self.assertIsNotNone(review)
        database.append_mission_event(self.task_id, "test", actor="main", payload={"n": 2})
        self.assertFalse(shadow_review.mark_review_output(review["review_id"], {"items": []}))
        self.assertEqual("expired", database.get_shadow_review(review["review_id"])["status"])
        self.assertFalse(shadow_review.mark_review_output(review["review_id"], {"items": []}))

    def test_shadow_only_locks_planned_high_impact_actions_with_evidence(self):
        event = database.append_mission_event(self.task_id, "test", actor="main", payload={"ok": True})
        action = database.create_action(self.task_id, "dangerous", {"invocation": {"x": 1}, "impact": "high"})
        review = database.create_shadow_review(self.task_id, 0, event["cursor"], {})
        database.update_shadow_review(review["review_id"], "completed", {})
        items = shadow_review.apply_shadow_suggestions(self.task_id, review["review_id"], [{
            "type": "blind_spot", "claim": "impact", "impact": "high",
            "evidence_ids": [event["event_id"]], "affected_action_ids": [action["action_id"]],
            "requested_block": True,
        }])
        self.assertEqual(1, len(items[0]["lock_ids"]))
        self.assertTrue(database.action_blocked_by_lock(self.task_id, action["action_id"]))

    def test_shadow_hypothesis_version_mismatch_never_creates_lock(self):
        event = database.append_mission_event(self.task_id, "test", actor="main", payload={"ok": True})
        database.upsert_hypothesis(self.task_id, "hyp_1", "claim", "open", [event["event_id"]])
        action = database.create_action(self.task_id, "dangerous", {"invocation": {"x": 1}, "impact": "high"})
        review = database.create_shadow_review(self.task_id, 0, event["cursor"], {})
        database.update_shadow_review(review["review_id"], "completed", {})
        items = shadow_review.apply_shadow_suggestions(self.task_id, review["review_id"], [{
            "hypothesis_id": "hyp_1", "hypothesis_version": 99, "impact": "high",
            "evidence_ids": [event["event_id"]], "affected_action_ids": [action["action_id"]],
            "requested_block": True,
        }])
        self.assertTrue(items[0]["stale_hypothesis"])
        self.assertFalse(items[0]["lock_ids"])

    def test_hypotheses_and_findings_keep_evidence_references(self):
        hyp = database.upsert_hypothesis(
            self.task_id, "hyp_sql_1", "参数可能存在 SQL 注入", "supported", ["evt_1"], "对照响应差异"
        )
        self.assertEqual(1, hyp["version"])
        hyp2 = database.upsert_hypothesis(
            self.task_id, "hyp_sql_1", "参数可能存在 SQL 注入", "refuted", ["evt_2"], "对照未复现"
        )
        self.assertEqual(2, hyp2["version"])
        finding = database.upsert_finding(
            self.task_id, "finding_1", "疑似越权", "uncertain", "high", ["evt_2"],
            {"status": "not_retested"},
        )
        self.assertEqual(["evt_2"], finding["evidence_ids"])
        # Nonexistent evidence is retained for diagnostics, never a target finding.
        self.assertEqual("diagnostic", database.list_findings(self.task_id)[0]["status"])
        self.assertEqual("info", database.list_findings(self.task_id)[0]["severity"])

    def test_actions_have_lifecycle_and_active_lock_blocks_start(self):
        event = database.append_mission_event(self.task_id, "observation", actor="main", payload={"ok": True})
        action = database.create_action(
            self.task_id, "high impact probe", {"impact": "high"}, fingerprint="fp1"
        )
        lock = database.create_decision_lock(
            self.task_id, action["action_id"], {"evidence_ids": [event["event_id"]]}
        )
        self.assertTrue(database.activate_decision_lock(self.task_id, lock["lock_id"]))
        self.assertFalse(database.update_action(self.task_id, action["action_id"], "running"))
        self.assertTrue(database.resolve_decision_lock(self.task_id, lock["lock_id"], event["event_id"]))
        self.assertTrue(database.update_action(self.task_id, action["action_id"], "running"))
        self.assertTrue(database.update_action(self.task_id, action["action_id"], "completed"))

    def test_recovery_marks_running_actions_unknown_without_replay(self):
        action = database.create_action(self.task_id, "read-only probe", {})
        self.assertTrue(database.update_action(self.task_id, action["action_id"], "running"))
        self.assertEqual(1, database.mark_running_actions_unknown(self.task_id))
        self.assertEqual("unknown", database.get_action(self.task_id, action["action_id"])["status"])
        self.assertFalse(database.update_action(self.task_id, action["action_id"], "completed"))


if __name__ == "__main__":
    unittest.main()
