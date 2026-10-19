"""Local evidence replay of premature SPA completion and readable reports."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import database as db
from continuous_runtime import ContinuousRuntime
from mission_contract import build_contract
from mission_exploration import frontier, references, review_completion


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="autopt-completion-")
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.patch = patch.object(db, "DB_PATH", self.work / "test.db")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        db.init_db()
        self.url = "https://app.fixture.test/"
        self.tid = db.create_task(None, "completion fixture", self.url, 20)
        self.contract = build_contract(self.url, 20)
        db.update_task(self.tid, engine="continuous", current_round=2, task_contract_json=json.dumps(self.contract))
        self.runtime = ContinuousRuntime(self.tid, SimpleNamespace(work_dir=str(self.work)), contract=self.contract,
                                         budget=self.contract["budgets"])
        self.runtime._reserve_budget("test_units", 2)

    def event(self, url=None, status=200, body="", method="GET", **extra):
        return db.append_mission_event(self.tid, "test", payload={"request_kind": "target", "status": "success",
            "url": url or self.url, "http_status": status, "body": body, "method": method, **extra})

    def test_full_artifact_discovers_business_chunks_and_does_not_guess_api_origin(self):
        path = self.work / "full.js"
        path.write_text("HTTP 200\nContent-Type: text/javascript\n\n" + " " * 30000 +
            'const chunks=["assets/OrderService-abc.js","./vendor-react.js"]; this.request("/rest/order/detail",{}); const host="//api.fixture.test";', encoding="utf-8")
        source = self.event(url=self.url + "assets/entry.js", body="first preview only", stdout_artifact="full.js")
        result = frontier(self.tid, self.contract)
        self.assertEqual(self.url + "assets/OrderService-abc.js", result["pending"][0]["url"])
        self.assertEqual(source["event_id"], result["pending"][0]["source_event_id"])
        self.assertTrue(any(item["url"] == "https://api.fixture.test/" for item in result["outside_scope"]))
        self.assertEqual("/rest/order/detail", result["unresolved_api_paths"][0]["path"])
        self.assertFalse(any("rest/order" in item["url"] for item in result["pending"]))

    def test_no_value_and_static_spa_do_not_end_remaining_units(self):
        self.event(body='<script src="/assets/PaymentService-abc.js"></script>')
        for value in ("report", "stop"):
            reviewed = review_completion(self.runtime, {"decision": value, "reason": "纯静态SPA，没有继续价值"})
            self.assertEqual("redirect", reviewed["decision"])
            self.assertIn("PaymentService", reviewed["next_intent"])
            self.assertEqual(value, reviewed["completion_request"]["decision"])
        self.assertNotIn("stop_reason", self.runtime.checkpoint)

    def test_scope_blocker_is_partial_and_requires_real_service_reference(self):
        event = self.event(body='const backend="//api.fixture.test";')
        reviewed = review_completion(self.runtime, {"decision": "report", "termination": {
            "kind": "scope_blocked", "reason": "业务服务在未授权域名", "evidence_ids": [event["event_id"]]}})
        self.assertEqual("report", reviewed["decision"])
        self.assertEqual("coverage_limit", self.runtime.checkpoint["stop_reason"]["kind"])
        self.assertFalse(any(item["url"].startswith("https://api.fixture.test") for item in frontier(self.tid, self.contract)["pending"]))

    def test_malformed_blocker_cannot_bypass_completion_review(self):
        candidates = references('<a href="http://[invalid">bad</a><script src="./OrderService.js"></script>', self.url)
        self.assertTrue(any(item.get("url") == self.url + "OrderService.js" for item in candidates))
        for termination in ("scope_blocked", {"kind": "scope_blocked", "evidence_ids": "evt_fake"},
                            {"kind": "target_unavailable", "evidence_ids": [{"bad": "ref"}]}):
            reviewed = review_completion(self.runtime, {"decision": "report", "termination": termination})
            self.assertEqual("redirect", reviewed["decision"])

    def test_large_javascript_analysis_returns_valid_json_with_business_references(self):
        from mission_tools import build_mission_tools
        path = self.work / "large.js"
        path.write_text(";".join('this.request("/rest/order/' + str(i) + '/' + 'x' * 200 + '")' for i in range(140)) +
                        ';import("./PaymentService.js")', encoding="utf-8")
        self.event(url=self.url + "assets/entry.js", stdout_artifact="large.js")
        tool = next(t for t in build_mission_tools(self.runtime) if t.name == "analyze_artifact")
        result = tool.invoke({"path": "large.js", "mode": "javascript"})
        parsed = json.loads(result)
        self.assertLessEqual(len(result), 20000)
        self.assertTrue(parsed["truncated"])
        self.assertEqual(141, parsed["reference_count"])
        self.assertEqual(self.url + "assets/PaymentService.js", parsed["references"][0]["url"])

    def test_knowledge_search_uses_local_rag_and_charges_preparation_budget(self):
        from mission_tools import build_mission_tools
        tool = next(t for t in build_mission_tools(self.runtime) if t.name == "knowledge_search")
        entries = [{
            "id": 7,
            "title": "对象级授权检查",
            "category": "web",
            "content": "对相邻对象 ID 做只读对照，确认响应差异后再判断是否存在越权。",
            "source_task_id": 3,
            "source_task_title": "历史授权测试",
        }]
        before = self.runtime.usage.get("preparation_calls", 0)
        with patch("rag_store.rag_store.search", return_value=entries) as search:
            result = json.loads(tool.invoke({
                "query": "IDOR 越权", "limit": 3, "category": "web",
            }))
        search.assert_called_once_with("IDOR 越权", limit=3, category="web")
        self.assertEqual(before + 1, self.runtime.usage["preparation_calls"])
        self.assertEqual(1, result["count"])
        self.assertEqual("reference_knowledge_not_target_evidence", result["state"])
        self.assertEqual("历史授权测试", result["results"][0]["source_task_title"])

    def test_initial_target_slash_and_default_port_do_not_create_false_pending_work(self):
        contract = build_contract(self.url.rstrip('/'), 20, {'targets': [self.url.rstrip('/'), 'https://other.fixture.test/'], 'scope_revision': 1})
        self.event(url='https://app.fixture.test:443/')
        result = frontier(self.tid, contract)
        self.assertEqual(['https://other.fixture.test/'], [item['url'] for item in result['pending']])
        bare = build_contract('app.fixture.test', 20, {'targets': ['app.fixture.test', 'https://other.fixture.test/']})
        self.event(url='http://app.fixture.test/')
        self.assertEqual(['https://other.fixture.test/'], [item['url'] for item in frontier(self.tid, bare)['pending']])

    def test_sensitive_file_403_does_not_prove_whole_business_requires_login(self):
        event = self.event(url=self.url + ".git/config", status=403)
        rejected = review_completion(self.runtime, {"decision": "stop", "termination": {
            "kind": "needs_credentials", "evidence_ids": [event["event_id"]]}})
        self.assertEqual("redirect", rejected["decision"])
        auth = self.event(url=self.url + "api/account", status=401)
        accepted = review_completion(self.runtime, {"decision": "stop", "termination": {
            "kind": "needs_credentials", "reason": "账户接口返回401", "evidence_ids": [auth["event_id"]]}})
        self.assertEqual("stop", accepted["decision"])
        self.assertEqual("coverage_limit", self.runtime.checkpoint["stop_reason"]["kind"])

    def test_report_groups_status_and_method_deduplicates_and_escapes_folded_rows(self):
        from mission_report import generate_report
        self.event(url=self.url + "same?x=<script>alert(1)</script>")
        self.event(url=self.url + "same?x=<script>alert(1)</script>")
        self.event(url=self.url + "same", status=404, method="POST")
        snapshot = generate_report(self.tid, str(self.work / "report.md"), str(self.work / "report.html"))
        self.assertEqual([200, 404], [group["status"] for group in snapshot["http_groups"]])
        self.assertEqual(2, snapshot["http_groups"][0]["entries"][0]["count"])
        self.assertEqual("POST", snapshot["http_groups"][1]["entries"][0]["method"])
        for suffix in ("md", "html"):
            text = (self.work / ("report." + suffix)).read_text(encoding="utf-8")
            self.assertNotIn('<details class="request-group">', text)
            self.assertNotIn('HTTP 响应概览', text)
            self.assertNotIn('待验证与加固观察', text)
            self.assertNotIn(self.url + 'same', text)
            self.assertNotIn("目标测试证据索引", text)
            self.assertNotIn("<script>alert(1)</script>", text)
            self.assertNotIn("evt_", text)
        self.assertEqual(3, len(snapshot["target_event_ids"]))
        from server import _md_to_text
        plain = _md_to_text((self.work / "report.md").read_text(encoding="utf-8"))
        self.assertNotIn("<details", plain)
        self.assertNotIn("<table", plain)
        self.assertNotIn("HTTP 200", plain)

    def test_report_only_includes_confirmed_sensitive_file_evidence(self):
        from mission_report import generate_report
        self.event(url=self.url + 'ordinary-page')
        event = self.event(url=self.url + '.git/config', body='[core]\nrepositoryformatversion = 0', authenticated=False)
        db.upsert_finding(self.tid, 'git', '敏感配置泄露', 'confirmed', 'high', [event['event_id']], {'kind':'sensitive_file'})
        snapshot = generate_report(self.tid, str(self.work/'leak.md'), str(self.work/'leak.html'))
        self.assertEqual(1, len(snapshot['confirmed_findings']))
        text = (self.work/'leak.html').read_text(encoding='utf-8')
        self.assertIn(self.url + '.git/config', text)
        self.assertNotIn('ordinary-page', text)
        self.assertIn('HTTP 200 · 相关漏洞证据', text)

    def test_main_parses_public_explanation_followed_by_single_json_and_rejects_ambiguity(self):
        from continuous_agent import _parse_result
        value = {'decision':'continue', 'reason':'观察已保存', 'findings':[]}
        text = '本单元关键观察：' + '正文' * 1800 + '\n' + json.dumps(value, ensure_ascii=False)
        self.assertEqual(value, _parse_result(text))
        self.assertTrue(_parse_result('说明 {"decision":"stop"} 又说 {"decision":"report"}').get('parse_error'))
        self.assertEqual(4000, len(_parse_result('文' * 4000)['reason']))


if __name__ == "__main__":
    unittest.main()
