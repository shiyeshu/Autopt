"""Production-path acceptance with real local HTTP, SQLite and report files."""
from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
from contextlib import ExitStack, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import database as db
import task_logging
from catalog_gateway import CatalogExecutionGateway
from continuous_runtime import ContinuousRuntime
from mission_contract import build_contract, in_scope


class StableMissionTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="autopt-stable-")))
        self.stack.enter_context(patch.object(db, "DB_PATH", self.tmp / "test.db"))
        db.init_db()
        self.requests = []
        calls = self.requests
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                if self.path == "/redirect":
                    self.send_response(302); self.send_header("Location", "https://outside.invalid/")
                    self.end_headers(); return
                self.send_response(403 if self.path == "/blocked" else 200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                body = "[core]\nrepositoryformatversion = 0\n" if self.path == "/.git/config" else '<h1>Local fixture</h1><a href="/merchant/register">注册（短信验证）</a>'
                self.wfile.write(body.encode())
            def log_message(self, *args):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.stack.callback(self.http.server_close)
        self.stack.callback(self.http.shutdown)
        self.url = f"http://127.0.0.1:{self.http.server_port}/"
        self.project = db.create_project("stable acceptance")
        self.tid = db.create_task(self.project, "local acceptance", self.url, 1)
        self.contract = build_contract(self.url, 1)
        db.update_task(self.tid, engine="continuous", task_contract_json=json.dumps(self.contract))
        self.work = self.tmp / "work"
        self.work.mkdir()
        task_logging.set_task_context(task_id=self.tid, work_dir=str(self.work))
        self.stack.callback(task_logging.set_task_context)

    def runtime(self, budgets=None):
        return ContinuousRuntime(self.tid, CatalogExecutionGateway(self.tid, self.contract, str(self.work)),
            scope_check=lambda inv: in_scope(inv.get("target", ""), self.contract),
            contract=self.contract, budget={**self.contract["budgets"], **(budgets or {})})

    def request(self, runtime, path="", tool_id="http_request", options=None):
        action = runtime.plan_action("local proof", {"tool_id": tool_id, "target": self.url + path,
            "options": options or {}, "request_kind": "target"})
        return runtime.run_tool(action["action_id"])

    def test_real_http_redirect_is_observed_without_scope_escape(self):
        result = self.request(self.runtime(), "redirect")
        self.assertEqual(302, result.metadata["http_status"])
        self.assertEqual(["/redirect"], self.requests)
        self.assertEqual(1, db.get_mission_runtime(self.tid)["usage"]["target_requests"])

    def test_target_budget_rejects_before_second_request(self):
        runtime = self.runtime({"target_requests": 1})
        self.request(runtime)
        action = runtime.plan_action("another", {"tool_id": "http_request", "target": self.url, "request_kind": "target"})
        with self.assertRaises(PermissionError):
            runtime.run_tool(action["action_id"])
        self.assertEqual(["/"], self.requests)

    def test_unsupported_tool_does_not_count_as_target_or_test_unit(self):
        runtime = self.runtime()
        result = self.request(runtime, tool_id="not-installed")
        self.assertEqual("unsupported", result.status)
        self.assertEqual("adaptation", result.request_kind)
        self.assertEqual(0, runtime.usage.get("target_actions", 0))
        self.assertEqual(0, runtime.usage.get("target_requests", 0))
        self.assertEqual([], self.requests)

    def test_scope_blocks_sibling_hosts_before_execution(self):
        runtime = self.runtime()
        with self.assertRaises(PermissionError):
            runtime.plan_action("escape", {"tool_id": "http_request", "target": "https://outside.invalid/"})
        self.assertFalse(in_scope("https://sub.127.0.0.1/", self.contract))
        self.assertEqual([], self.requests)

    def test_observations_cannot_be_promoted_by_model_severity(self):
        event = self.request(self.runtime()).metadata["event"]
        for kind in ("registration_endpoint", "missing_csp", "missing_xfo", "cors_headers", "server_banner", "hsts_options"):
            finding = db.upsert_finding(self.tid, kind, "model says critical", "confirmed", "critical",
                [event["event_id"]], {"kind": kind, "verified": True})
            self.assertEqual("informational", finding["status"])
            self.assertEqual("info", finding["severity"])

    def test_diagnostic_and_cross_task_event_are_never_vulnerabilities(self):
        event = db.append_mission_event(self.tid, "diagnostic", summary="脚本引擎失败")
        finding = db.upsert_finding(self.tid, "diag", "脚本引擎失败", "confirmed", "high", [event["event_id"]])
        self.assertEqual("diagnostic", finding["status"])
        other = db.create_task(self.project, "other", self.url)
        finding = db.upsert_finding(other, "cross", "cross-task", "confirmed", "high", [event["event_id"]])
        self.assertEqual("diagnostic", finding["status"])

    def test_supported_proof_uses_real_response_and_cannot_accept_403(self):
        runtime = self.runtime()
        good = self.request(runtime, ".git/config").metadata["event"]
        finding = db.upsert_finding(self.tid, "git", "git exposed", "confirmed", "critical", [good["event_id"]], {"kind": "sensitive_file"})
        self.assertEqual("confirmed", finding["status"])
        self.assertEqual("medium", finding["severity"])
        bad = self.request(runtime, "blocked").metadata["event"]
        finding = db.upsert_finding(self.tid, "no", "same claim", "confirmed", "critical", [bad["event_id"]], {"kind": "sensitive_file"})
        self.assertEqual("uncertain", finding["status"])

    def test_assets_include_scope_and_evidence_and_keep_tasks_separate(self):
        from mission_assets import sync_assets
        self.request(self.runtime())
        sync_assets(self.tid, self.contract)
        assets = db.list_assets(self.project)
        self.assertTrue(any(a["asset_type"] == "port" for a in assets))
        self.assertTrue(all(json.loads(a["detail"])["evidence_ids"] for a in assets))
        other = db.create_task(self.project, "second", self.url)
        db.add_asset(self.project, "url", self.url, task_id=other)
        self.assertEqual(2, len([a for a in db.list_assets(self.project) if a["asset_type"] == "url" and a["value"] == self.url]))

    def test_main_worker_preparation_then_target_and_one_independent_report(self):
        import server
        from langchain_core.messages import AIMessage, ToolMessage
        worker = server.MissionWorker(self.tid, self.url, 1, self.project,
            str(self.tmp / "ui.log"), str(self.tmp / "core.log"), None, "", str(self.work))
        worker.engine = "continuous"
        worker.running = True
        responses = [0]
        def model(model, messages, display, **kwargs):
            responses[0] += 1
            if responses[0] == 1:
                return AIMessage(content='{"decision":"continue","reason":"本地准备"}'), False
            if responses[0] == 2:
                return AIMessage(content="", tool_calls=[{"id": "req1", "name": "http_request", "args": {"url": self.url}}]), False
            output = json.loads(next(m.content for m in reversed(messages) if isinstance(m, ToolMessage)))
            return AIMessage(content=json.dumps({"decision": "report", "reason": "已完成首次请求", "findings": [
                {"id": "register", "title": "可批量注册", "status": "confirmed", "severity": "high", "evidence_ids": [output["event_id"]],
                 "verification": {"kind": "registration_endpoint"}}
            ]})), False
        with patch("agents._invoke_llm", side_effect=model), patch("agents.create_llm"):
            with patch.object(server.config, "get_timestamped_report_paths", return_value=(str(self.tmp / "report.md"), str(self.tmp / "report.html"))):
                with patch.dict("os.environ", {"OPENAI_API_KEY": "offline-local-fixture"}):
                    worker.run()
        self.assertEqual("", worker.last_error)
        self.assertEqual("completed", worker.status)
        usage = db.get_mission_runtime(self.tid)["usage"]
        self.assertEqual(1, usage["test_units"])
        self.assertEqual(1, usage["target_requests"])
        self.assertEqual(1, usage["report_runs"])
        self.assertEqual(3, usage["model_calls"])
        self.assertEqual(1, db.get_task(self.tid)["current_round"])
        self.assertTrue(Path(worker.current_report["html"]).is_file())
        content = Path(worker.current_report["md"]).read_text(encoding="utf-8")
        self.assertIn("已确认漏洞：0", content)
        self.assertEqual(1, len(self.requests))

    def test_premature_no_value_reports_continue_through_configured_units(self):
        import server
        from langchain_core.messages import AIMessage
        contract = build_contract(self.url, 3)
        db.update_task(self.tid, max_rounds=3, task_contract_json=json.dumps(contract))
        worker = server.MissionWorker(self.tid, self.url, 3, self.project,
            str(self.tmp / "ui.log"), str(self.tmp / "core.log"), None, "", str(self.work))
        worker.engine = "continuous"
        worker.running = True
        calls = []
        def model(model, messages, display, **kwargs):
            calls.append(len(messages))
            if len(calls) % 2:
                return AIMessage(content="", tool_calls=[{"id": "req" + str(len(calls)), "name": "http_request",
                    "args": {"url": self.url + "business/" + str(len(calls))}}]), False
            return AIMessage(content=json.dumps({"decision": "report", "reason": "纯静态 SPA，无继续价值"})), False
        with patch("agents._invoke_llm", side_effect=model), patch("agents.create_llm"), patch.dict("os.environ", {"OPENAI_API_KEY": "offline-fixture"}), patch.object(server.config,
                "get_timestamped_report_paths", return_value=(str(self.tmp / "completion.md"), str(self.tmp / "completion.html"))):
            worker.run()
        usage = db.get_mission_runtime(self.tid)["usage"]
        self.assertEqual("completed", worker.status)
        self.assertEqual(3, usage["test_units"])
        self.assertEqual(3, usage["target_requests"])
        self.assertEqual(1, usage["report_runs"])
        reviews = [e for e in db.all_mission_events(self.tid, kinds=["observation"])
                   if e["payload"].get("type") == "completion_review"]
        self.assertEqual(2, len(reviews))
        self.assertEqual(3, len(set(self.requests)))

    def test_structured_completion_tool_and_nonstream_public_reply_are_visible(self):
        from langchain_core.messages import AIMessage
        from continuous_agent import run_main_unit
        runtime = self.runtime()
        prose = '正在验证首页与业务入口。' + '公开执行说明。' * 250 + 'PUBLIC_REPLY_END'
        response = AIMessage(content=prose, tool_calls=[{'id':'finish', 'name':'complete_unit', 'args':{
            'decision':'continue', 'summary':'已完成当前观察', 'next_intent':'验证订单接口'}}])
        logs = []
        with patch('agents._invoke_llm', return_value=(response, False)), patch('agents.create_llm'), patch('agents.write_ui_log', side_effect=logs.append):
            result = run_main_unit(self.url, '', '', 1, 1, runtime=runtime)
        self.assertFalse(result['main_decision'].get('parse_error'))
        self.assertEqual('continue', result['main_decision']['decision'])
        self.assertIn('PUBLIC_REPLY_END', '\n'.join(logs))
        self.assertTrue(any('单元结论' in line for line in logs))
        self.assertEqual(0, runtime.usage.get('target_requests', 0))

    def test_mid_unit_user_input_is_read_before_next_model_call(self):
        from langchain_core.messages import AIMessage
        from continuous_agent import run_main_unit
        calls, logs = [], []
        other = db.create_task(self.project, "other task", self.url, 1)
        db.append_task_requirement(other, "OTHER_TASK_INSTRUCTION")
        def model(model, messages, display, **kwargs):
            calls.append([str(message.content) for message in messages])
            if len(calls) == 1:
                db.append_task_requirement(self.tid, "【用户插话】仅检查登录入口，不提交数据")
                return AIMessage(content="", tool_calls=[{"id": "read", "name": "http_request", "args": {"url": self.url}}]), False
            return AIMessage(content="", tool_calls=[{"id": "done", "name": "complete_unit", "args": {
                "decision": "continue", "summary": "已按人工指令调整", "next_intent": "检查登录入口"}}]), False
        with patch('agents._invoke_llm', side_effect=model), patch('agents.create_llm'), patch('agents.write_ui_log', side_effect=logs.append):
            result = run_main_unit(self.url, '', '', 1, 1, runtime=self.runtime())
        self.assertEqual(2, len(calls))
        self.assertIn("仅检查登录入口", '\n'.join(calls[1]))
        self.assertEqual([], self.requests)
        self.assertNotIn("OTHER_TASK_INSTRUCTION", '\n'.join(calls[1]))
        self.assertFalse(result['main_decision'].get('parse_error'))
        self.assertTrue(any('[USER]' in line and '已读取' in line for line in logs))

    def test_user_input_during_final_response_is_handled_before_unit_completes(self):
        from langchain_core.messages import AIMessage
        from continuous_agent import run_main_unit
        for structured in (False, True):
            with self.subTest(structured=structured):
                calls = []
                previous = db.get_task_requirements(self.tid)
                def model(model, messages, display, **kwargs):
                    calls.append([str(message.content) for message in messages])
                    if len(calls) == 1:
                        db.append_task_requirement(self.tid, f"【用户插话】FINAL_UPDATE_{structured}")
                    if structured:
                        return AIMessage(content='', tool_calls=[{'id': 'finish', 'name': 'complete_unit', 'args': {
                            'decision': 'continue', 'summary': '当前观察完成', 'next_intent': '继续'}}]), False
                    return AIMessage(content='{"decision":"continue","reason":"当前观察完成"}'), False
                with patch('agents._invoke_llm', side_effect=model), patch('agents.create_llm'), patch('agents.write_ui_log'):
                    run_main_unit(self.url, previous, '', 1, 1, runtime=self.runtime())
                self.assertEqual(2, len(calls))
                self.assertIn(f'FINAL_UPDATE_{structured}', '\n'.join(calls[1]))

    def test_server_console_suppresses_task_payload_and_provider_http_logging(self):
        import logging
        from server_logging import configure_server_logging
        configure_server_logging()
        buffer = io.StringIO()
        handler = logging.StreamHandler(buffer)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            logging.getLogger('httpx').warning('HTTP Request secret-payload')
            logging.getLogger('autopt.task.tools').error('[SYSTEM TOOL] secret-task')
            logging.getLogger('autopt.server.test').warning('server-event')
        finally:
            root.removeHandler(handler)
        self.assertNotIn('secret', buffer.getvalue())
        self.assertIn('server-event', buffer.getvalue())

    def test_report_escapes_target_text_and_does_not_mix_diagnostics(self):
        from mission_report import generate_report
        db.append_mission_event(self.tid, "diagnostic", summary="INTERNAL_ENGINE_FAILURE secret-local-path")
        event = self.request(self.runtime()).metadata["event"]
        db.upsert_finding(self.tid, "x", "<script>alert(1)</script>", "confirmed", "critical", [event["event_id"]])
        md, html = self.tmp / "out.md", self.tmp / "out.html"
        snapshot = generate_report(self.tid, str(md), str(html))
        rendered = html.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertNotIn("INTERNAL_ENGINE_FAILURE", rendered)
        self.assertEqual([], snapshot["confirmed_findings"])
        self.assertEqual(1, snapshot["diagnostic_count"])

    def test_create_defaults_to_continuous_and_resume_keeps_session_and_usage(self):
        import server
        manager = server.MissionManager()
        with patch.object(server.config, "PROJECT_ROOT", self.tmp), patch.object(server, "PROJECT_ROOT", self.tmp), patch("threading.Thread.start"):
            created = manager.start(self.url, 1, project_id=self.project, task_title="new task")
            self.assertEqual("continuous", created["engine"])
            row = db.get_task(created["task_id"])
            self.assertEqual("continuous", row["engine"])
            current = manager._get(created["task_id"])
            current.running = False
            runtime = ContinuousRuntime(row["id"], CatalogExecutionGateway(row["id"], self.contract, str(self.work)),
                                        budget=self.contract["budgets"], contract=self.contract)
            runtime.reserve("test_units")
            runtime.reserve("target_requests")
            runtime.checkpoint["session_messages"] = [{"type": "human", "data": {"content": "persisted session", "type": "human"}}]
            db.save_runtime_checkpoint(row["id"], runtime.checkpoint)
            db.update_task(row["id"], current_round=1, status="stopped")
            resumed = manager.start(self.url, 2, resume_task_id=row["id"], task_title="continue")
            self.assertEqual(row["id"], resumed["task_id"])
            self.assertEqual("continuous", resumed["engine"])
            self.assertEqual(3, db.get_task(row["id"])["max_rounds"])
            persisted = db.get_mission_runtime(row["id"])
            self.assertEqual(1, persisted["usage"]["test_units"])
            self.assertEqual("persisted session", persisted["checkpoint"]["session_messages"][0]["data"]["content"])
            with self.assertRaises(RuntimeError):
                manager.start(self.url, 1, resume_task_id=row["id"])

    def test_autonomous_contract_has_no_implicit_unit_or_resource_limit(self):
        contract = build_contract(self.url, 0)
        self.assertEqual('autonomous', contract['completion_mode'])
        self.assertTrue(all(value is None for value in contract['budgets'].values()))
        for units in (-1, 1001, True, None):
            with self.subTest(units=units), self.assertRaises(ValueError):
                build_contract(self.url, units)

    def test_autonomous_worker_runs_past_old_attempt_limit_and_finishes_by_model_decision(self):
        import server
        from langchain_core.messages import AIMessage
        contract = build_contract(self.url, 0)
        instruction = '优先验证业务入口，只读，不提交注册数据；完成后说明覆盖边界。'
        db.append_task_requirement(self.tid, instruction)
        db.update_task(self.tid, max_rounds=0, task_contract_json=json.dumps(contract))
        worker = server.MissionWorker(self.tid, self.url, 0, self.project,
            str(self.tmp / 'ui.log'), str(self.tmp / 'core.log'), None, '', str(self.work))
        worker.engine, worker.running = 'continuous', True
        (self.work / 'fixture.txt').write_text('Local read-only preparation evidence', encoding='utf-8')
        calls = []
        def model(model, messages, display, **kwargs):
            calls.append([str(message.content) for message in messages])
            unit = (len(calls) + 1) // 2
            if len(calls) % 2:
                if unit <= 4:
                    return AIMessage(content='', tool_calls=[{'id': f'prepare{unit}', 'name': 'read_artifact', 'args': {'path': 'fixture.txt'}}]), False
                return AIMessage(content='', tool_calls=[{'id': f'http{unit}', 'name': 'http_request', 'args': {'url': self.url + f'business/{unit}'}}]), False
            return AIMessage(content='', tool_calls=[{'id': f'finish{unit}', 'name': 'complete_unit', 'args': {
                'decision': 'report' if unit == 10 else 'continue', 'summary': '已完成用户要求的只读验证' if unit == 10 else '继续检查下一个业务入口', 'next_intent': '' if unit == 10 else '验证业务入口'}}]), False
        with patch('agents._invoke_llm', side_effect=model), patch('agents.create_llm'), patch.dict('os.environ', {'OPENAI_API_KEY': 'offline-fixture'}), patch.object(server.config,
                'get_timestamped_report_paths', return_value=(str(self.tmp / 'autonomous.md'), str(self.tmp / 'autonomous.html'))):
            worker.run()
        persisted = db.get_mission_runtime(self.tid)
        self.assertEqual('completed', worker.status)
        self.assertEqual(6, persisted['usage']['test_units'])
        self.assertEqual(1, persisted['usage']['report_runs'])
        self.assertIsNone(persisted['config']['budget']['test_units'])
        self.assertEqual('autonomous_complete', persisted['checkpoint']['stop_reason']['kind'])
        self.assertEqual(6, len(self.requests))
        self.assertIn(instruction, '\n'.join(calls[0]))
        self.assertNotIn('未达到单元上限时', '\n'.join(calls[0]))
        self.assertIn('不限制（AI 自主结束）', Path(worker.current_report['md']).read_text(encoding='utf-8'))

    def test_autonomous_resume_preserves_zero_and_can_switch_to_bounded(self):
        import server
        manager = server.MissionManager()
        with patch.object(server, 'mission_manager', manager), patch.object(server.config, 'PROJECT_ROOT', self.tmp), patch.object(server, 'PROJECT_ROOT', self.tmp), patch('threading.Thread.start'):
            created = manager.start(self.url, 0, requirement='本轮只读分析', task_title='autonomous')
            tid = created['task_id']
            self.assertIn('本轮只读分析', db.get_task_requirements(tid))
            contract = json.loads(db.get_task(tid)['task_contract_json'])
            runtime = ContinuousRuntime(tid, CatalogExecutionGateway(tid, contract, str(self.work)), contract=contract, budget=contract['budgets'])
            runtime.reserve('test_units')
            db.update_task(tid, current_round=1, status='stopped')
            manager._get(tid).running = False
            resumed = server.task_input(tid, server.TaskInputReq(content='自主继续', rounds=0))['task']
            self.assertEqual(0, resumed['max_rounds'])
            self.assertIsNone(resumed['effective_config']['budgets']['test_units'])
            manager._get(tid).running = False
            bounded = server.task_input(tid, server.TaskInputReq(content='再做两单元', rounds=2))['task']
            self.assertEqual(3, bounded['max_rounds'])
            self.assertEqual(3, bounded['effective_config']['budgets']['test_units'])
            with self.assertRaises(ValueError):
                manager.start(self.url, 0, engine='legacy')

    def test_live_user_scope_amendment_reaches_runtime_and_gateway_without_restart(self):
        import server
        alias = self.url.replace('127.0.0.1', 'localhost')
        runtime = self.runtime()
        with self.assertRaises(PermissionError):
            runtime.plan_action('initially outside', {'tool_id': 'http_request', 'target': alias})
        worker = server.MissionWorker(self.tid, self.url, 1, self.project,
            str(self.tmp / 'ui.log'), str(self.tmp / 'core.log'), None, '', str(self.work))
        worker.engine, worker.running, worker.main_state = 'continuous', True, 'OBSERVING'
        manager = server.MissionManager()
        manager._workers[self.tid] = worker
        intent = {'targets': [alias], 'expansion': 'exact', 'changes_scope': True}
        with patch.object(server, 'mission_manager', manager), patch('mission_scope.interpret_instruction', return_value=intent):
            result = server.task_input(self.tid, server.TaskInputReq(content='追加测试目标 ' + alias))
        self.assertTrue(result['scope_updated'])
        action = runtime.plan_action('newly authorized', {'tool_id': 'http_request', 'target': alias, 'request_kind': 'target'})
        self.assertEqual(200, runtime.run_tool(action['action_id']).metadata['http_status'])
        self.assertIn(alias, worker.to_dict()['targets'])
        self.assertEqual(self.contract['budgets'], runtime.contract['budgets'])
        planned = runtime.plan_action('must revalidate', {'tool_id': 'http_request', 'target': alias, 'request_kind': 'target'})
        db.apply_task_instruction(self.tid, '排除 localhost', {'excluded_hosts': ['localhost']})
        with self.assertRaises(PermissionError):
            runtime.run_tool(planned['action_id'])
        self.assertEqual(1, len(self.requests))
        self.assertIn('localhost', json.loads(db.get_task(self.tid)['task_contract_json'])['excluded_hosts'])

    def test_multitarget_worker_covers_both_hosts_in_one_unit_and_reports_them_together(self):
        import server
        from langchain_core.messages import AIMessage
        from mission_scope import resolve_start_scope
        alias = self.url.replace('127.0.0.1', 'localhost')
        primary, scope = resolve_start_scope('', [self.url, alias], 'targets', '')
        contract = build_contract(primary, 1, scope)
        db.update_task(self.tid, task_contract_json=json.dumps(contract))
        worker = server.MissionWorker(self.tid, primary, 1, self.project,
            str(self.tmp / 'ui.log'), str(self.tmp / 'core.log'), None, '', str(self.work))
        worker.engine, worker.running = 'continuous', True
        calls = []
        def model(model, messages, display, **kwargs):
            calls.append([str(message.content) for message in messages])
            if len(calls) == 1:
                return AIMessage(content='', tool_calls=[{'id': f'host{i}', 'name': 'http_request', 'args': {'url': url}} for i, url in enumerate([self.url, alias])]), False
            return AIMessage(content='', tool_calls=[{'id': 'done', 'name': 'complete_unit', 'args': {'decision': 'report', 'summary': '两个目标均已请求'}}]), False
        with patch('agents._invoke_llm', side_effect=model), patch('agents.create_llm'), patch.dict('os.environ', {'OPENAI_API_KEY': 'offline-fixture'}), patch.object(server.config,
                'get_timestamped_report_paths', return_value=(str(self.tmp / 'multi.md'), str(self.tmp / 'multi.html'))):
            worker.run()
        self.assertEqual('completed', worker.status)
        self.assertEqual(2, len(self.requests))
        self.assertEqual(1, db.get_mission_runtime(self.tid)['usage']['test_units'])
        snapshot = json.loads(Path(worker.current_report['md']).with_suffix('.json').read_text(encoding='utf-8'))
        self.assertEqual([self.url, alias], snapshot['targets'])
        self.assertIn('任务目标 · 2 项', Path(worker.current_report['md']).read_text(encoding='utf-8'))
        self.assertIn(alias, '\n'.join(calls[0]))

    def test_external_api_multitarget_entry_and_status_keep_the_entire_scope(self):
        import server
        import external_api
        manager = server.MissionManager()
        alias = self.url.replace('127.0.0.1', 'localhost')
        with patch.object(server, 'mission_manager', manager), patch.object(server.config, 'PROJECT_ROOT', self.tmp), patch.object(server, 'PROJECT_ROOT', self.tmp), patch('threading.Thread.start'):
            result = external_api.start_mission(external_api.MissionStartReq(targets=[self.url, alias], start_mode='targets', max_rounds=0), _rec={})
        self.assertEqual([self.url, alias], result['targets'])
        self.assertEqual('targets', result['start_mode'])
        self.assertEqual({'127.0.0.1', 'localhost'}, set(result['scope']['scope_hosts']))
        self.assertEqual(0, result['max_rounds'])

    def test_process_output_does_not_leak_into_server_console(self):
        from process_runner import run_argv
        import sys
        with redirect_stdout(io.StringIO()) as output:
            result = run_argv([sys.executable, "-c", "print('task-only-output')"], str(self.work))
        self.assertEqual("", output.getvalue())
        self.assertIn("task-only-output", result.stdout)

    def test_contract_rejects_invalid_scope_and_accepts_ipv6(self):
        self.assertEqual(["::1"], build_contract("::1", 1)["scope_hosts"])
        self.assertTrue(in_scope("http://[::1]:8080/", build_contract("::1", 1)))
        for override in ({"scope_hosts": ["bad_host.invalid"]}, {"scope_hosts": ["file://localhost/x"]},
                         {"scope_hosts": ["https://x.invalid:99999/"]}, {"allow_unmetered_tools": "false"},
                         {"model_calls": True}, {"target_requests": 1.5}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                build_contract(self.url, 1, override)
        self.assertFalse(in_scope("http://127.0.0.1:99999/", self.contract))
        with self.assertRaises(ValueError):
            build_contract("file://localhost/x", 1)

    def test_process_timeout_and_cancel_kill_launched_process(self):
        import sys
        import time
        from process_runner import run_argv
        for cancel in (False, True):
            event = threading.Event()
            timer = threading.Timer(0.15, event.set) if cancel else None
            if timer:
                timer.start()
            started = time.monotonic()
            result = run_argv([sys.executable, "-c", "import time; time.sleep(20)"], str(self.work),
                              timeout=0.3, stop_event=event)
            if timer:
                timer.join()
            self.assertEqual("cancelled" if cancel else "timeout", result.status)
            self.assertLess(time.monotonic() - started, 5)
            self.assertIsNotNone(result.exit_code)

    def test_catalog_unknown_entry_never_runs_and_bad_manifest_is_isolated(self):
        from tool_catalog import discover
        marker = self.tmp / "unexpected"
        (self.tmp / "unknown.py").write_text("from pathlib import Path; Path(" + repr(str(marker)) + ").touch()", encoding="utf-8")
        (self.tmp / "broken.py").write_text("raise RuntimeError('must not execute')", encoding="utf-8")
        (self.tmp / "broken.autopt.json").write_text('{"parameters": []}', encoding="utf-8")
        with patch("tool_catalog.shutil.which", return_value=None):
            result = discover(self.tmp)
        status = {item["tool_id"]: item["status"] for item in result["tools"]}
        self.assertEqual("discovered", status["unknown"])
        self.assertEqual("failed", status["broken"])
        self.assertFalse(marker.exists())

    def test_catalog_rejects_modified_entry_until_discovery(self):
        from tool_capabilities import inspect_tool
        from tool_catalog import get_profile
        script = self.tmp / "fixture.py"
        script.write_text("print('old')", encoding="utf-8")
        first = inspect_tool("fixture", str(script))
        db.upsert_tool_capability("fixture", first["fingerprint"], str(script), {}, "ready")
        script.write_text("print('new version')", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "tool_stale"):
            get_profile("fixture")
        second = inspect_tool("fixture", str(script))
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])
        self.assertEqual(second["fingerprint"], get_profile("fixture")["fingerprint"])

    def test_model_tokens_are_accounted_even_when_response_exceeds_budget(self):
        from langchain_core.messages import AIMessage
        runtime = self.runtime({"tokens": 2})
        runtime.reserve("model_calls")
        runtime.record_model_response(AIMessage(content="done", usage_metadata={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5}))
        self.assertEqual(5, db.get_mission_runtime(self.tid)["usage"]["tokens"])
        with self.assertRaisesRegex(PermissionError, "tokens"):
            runtime.reserve("model_calls")
        self.assertEqual(1, db.get_mission_runtime(self.tid)["usage"]["model_calls"])

    def test_unknown_model_evidence_is_diagnostic_instead_of_crashing_task(self):
        from continuous_agent import run_main_unit
        response = json.dumps({"decision": "continue", "findings": [{"id": "bad", "title": "claim", "evidence_ids": ["invented"]}]})
        with patch("agents.execute_agent_logic", return_value=response):
            result = run_main_unit(self.url, "", "", 1, 1, runtime=self.runtime())
        self.assertEqual([], result["main_decision"]["findings"][0]["evidence_ids"])
        self.assertEqual("uncertain", result["main_decision"]["findings"][0]["status"])
        self.assertTrue(any(e["kind"] == "diagnostic" for e in db.all_mission_events(self.tid)))

    def test_session_compaction_preserves_current_tool_protocol_and_checkpoint(self):
        from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
        runtime = self.runtime()
        db.set_setting("MAIN_CONTEXT_WINDOW_TOKENS", 8192)
        runtime.session_messages[:] = [SystemMessage(content="system"), HumanMessage(content="old"),
            AIMessage(content="x" * 130000), HumanMessage(content="current"),
            AIMessage(content="", tool_calls=[{"id": "active", "name": "http_request", "args": {}}]),
            ToolMessage(content="y" * 3000, tool_call_id="active"), AIMessage(content="done")]
        runtime.before_model_call()
        runtime.save_session()
        restored = self.runtime().session_messages
        self.assertLess(sum(len(str(m.content)) for m in restored), 10000)
        self.assertEqual("active", restored[-3].tool_calls[0]["id"])
        self.assertEqual("active", restored[-2].tool_call_id)

    def test_nmap_standard_doctype_parses_services_without_entities(self):
        from execution_gateway import ToolRunResult
        data = '<?xml version="1.0"?><!DOCTYPE nmaprun><nmaprun><host><address addr="127.0.0.1"/><ports><port protocol="tcp" portid="8080"><state state="open"/><service name="http-proxy"/></port></ports></host></nmaprun>'
        result = CatalogExecutionGateway.parse_tool_result("nmap", ToolRunResult("success", 0, data))
        self.assertEqual(8080, result.metadata["services"][0]["port"])

    def test_model_connection_failure_stops_without_retry_or_test_unit(self):
        import server
        worker = server.MissionWorker(self.tid, self.url, 1, self.project,
            str(self.tmp / "ui.log"), str(self.tmp / "core.log"), None, "", str(self.work))
        worker.engine = "continuous"
        worker.running = True
        with patch("agents._invoke_llm", side_effect=ConnectionError("offline test connection failure")) as model, patch("agents.create_llm"):
            with patch.object(server.config, "get_timestamped_report_paths", return_value=(str(self.tmp / "report.md"), str(self.tmp / "report.html"))):
                with patch.dict("os.environ", {"OPENAI_API_KEY": "offline-local-fixture"}):
                    worker.run()
        self.assertEqual(1, model.call_count)
        self.assertEqual("failed", worker.status)
        usage = db.get_mission_runtime(self.tid)["usage"]
        self.assertEqual(0, usage["test_units"])
        self.assertEqual(0, usage["target_requests"])
        self.assertEqual(1, usage["model_calls"])
        self.assertEqual(1, usage["report_runs"])
        self.assertEqual("completed", db.get_task(self.tid)["report_status"])

    def test_directory_refresh_reuses_verified_help_without_repeating_probe(self):
        from tool_catalog import discover, catalog_index
        script = self.tmp / "custom.py"
        script.write_text("print('--url --help --version')", encoding="utf-8")
        script.with_suffix(".autopt.json").write_text(json.dumps({"target_flag": "--url", "parameters": {}}), encoding="utf-8")
        with patch("tool_catalog.shutil.which", return_value=None):
            first = discover(self.tmp)
            with patch("process_runner.run_argv", side_effect=AssertionError("cached help must not execute")):
                second = discover(self.tmp)
        self.assertEqual("ready", first["tools"][0]["status"])
        self.assertTrue(second["tools"][0]["cached"])
        with patch("tool_catalog.tools_root", return_value=self.tmp):
            self.assertTrue(next(t for t in catalog_index() if t["tool_id"] == "custom")["executable"])

    def test_renamed_account_does_not_recreate_bootstrap_admin(self):
        db.create_user("renamed-owner", "hash", "salt")
        import auth
        auth._ensure_default_user()
        self.assertIsNone(db.get_user("admin"))
        self.assertTrue(db.has_users())

    def test_noninteractive_installer_does_not_block_on_hidden_password_input(self):
        import install
        with patch("sys.stdin.isatty", return_value=False), patch("getpass.getpass", side_effect=AssertionError("must not prompt")):
            self.assertEqual("", install.ask("API Key", secret=True))

    def test_authenticated_responses_are_not_unauthenticated_disclosure(self):
        from execution_gateway import ToolRunResult
        runtime = self.runtime()
        event = self.request(runtime, ".git/config", options={"headers": {"Authorization": "Bearer local-test"}}).metadata["event"]
        finding = db.upsert_finding(self.tid, "auth", "sensitive", "confirmed", "high", [event["event_id"]], {"kind": "sensitive_file"})
        self.assertEqual("uncertain", finding["status"])
        with patch("tool_catalog.build_argv", return_value=({"tool_id": "curl", "fingerprint": "fixture"}, ["fixture"], 1)), patch("process_runner.run_argv", return_value=ToolRunResult("success", 0, "HTTP/1.1 200 OK\n\n[core]\nrepositoryformatversion = 0\n")):
            result = self.request(runtime, ".git/config", tool_id="curl", options={"headers": {"Cookie": "session=fixture"}})
        self.assertTrue(result.metadata["authenticated"])
        finding = db.upsert_finding(self.tid, "curl-auth", "sensitive", "confirmed", "high", [result.metadata["event"]["event_id"]], {"kind": "sensitive_file"})
        self.assertEqual("uncertain", finding["status"])

    def test_private_key_verifier_requires_parseable_key_not_marker_text(self):
        from finding_policy import _contains_private_key
        from cryptography.hazmat.primitives.asymmetric import ed25519
        from cryptography.hazmat.primitives import serialization
        self.assertFalse(_contains_private_key("-----BEGIN PRIVATE KEY-----\n" + "x" * 100 + "\n-----END PRIVATE KEY-----"))
        key = ed25519.Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        self.assertTrue(_contains_private_key(key.decode()))

    def test_default_task_has_only_test_unit_limit_and_explicit_limits_are_optional(self):
        contract = build_contract(self.url, 10)
        self.assertEqual(10, contract["budgets"]["test_units"])
        self.assertTrue(all(value is None for key, value in contract["budgets"].items() if key != "test_units"))
        self.assertEqual("disabled", contract["token_budget_mode"])
        explicit = build_contract(self.url, 10, {"tokens": 192000})
        self.assertEqual("explicit", explicit["token_budget_mode"])
        self.assertEqual(192000, explicit["budgets"]["tokens"])

    def test_token_stop_mid_unit_is_reported_as_partial_and_preserves_evidence(self):
        import server
        from langchain_core.messages import AIMessage
        contract = build_contract(self.url, 10, {"tokens": 1})
        db.update_task(self.tid, max_rounds=10, task_contract_json=json.dumps(contract))
        worker = server.MissionWorker(self.tid, self.url, 10, self.project,
            str(self.tmp / "ui.log"), str(self.tmp / "core.log"), None, "", str(self.work))
        worker.engine = "continuous"
        worker.running = True
        response = AIMessage(content="", tool_calls=[{"id": "real-http", "name": "http_request", "args": {"url": self.url}}],
            usage_metadata={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2})
        with patch("agents._invoke_llm", return_value=(response, False)) as model, patch("agents.create_llm"), patch.dict("os.environ", {"OPENAI_API_KEY": "offline-fixture"}):
            with patch.object(server.config, "get_timestamped_report_paths", return_value=(str(self.tmp / "partial.md"), str(self.tmp / "partial.html"))):
                worker.run()
        self.assertEqual(1, model.call_count)
        self.assertEqual("stopped", worker.status)
        self.assertEqual("BUDGET_EXHAUSTED", worker.main_state)
        runtime = db.get_mission_runtime(self.tid)
        self.assertEqual(1, runtime["usage"]["test_units"])
        self.assertEqual(1, runtime["usage"]["target_requests"])
        self.assertEqual(1, runtime["usage"]["report_runs"])
        self.assertEqual("tokens", runtime["checkpoint"]["stop_reason"]["budget"])
        report = json.loads(Path(worker.current_report["md"]).with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual("budget", report["termination"]["kind"])
        self.assertTrue(any("手动设置的上限" in note for note in report["coverage_limitations"]))
        self.assertFalse(any("SYSTEM:" in e["summary"] for e in db.all_mission_events(self.tid) if e["kind"] == "diagnostic"))

    def test_per_call_context_trimming_retains_json_and_tool_pairs(self):
        from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
        runtime = self.runtime()
        db.set_setting("MAIN_CONTEXT_WINDOW_TOKENS", 8192)
        runtime.session_messages[:] = [SystemMessage(content="scope"), HumanMessage(content="current request")]
        for i in range(12):
            runtime.session_messages += [AIMessage(content="", tool_calls=[{"id": str(i), "name": "http_request", "args": {"url": self.url}}]),
                ToolMessage(content=json.dumps({"event_id": "evt_" + str(i), "status": "success", "artifact": "responses/" + str(i), "stdout": "response" * 1200}), tool_call_id=str(i))]
        runtime.before_model_call()
        self.assertLess(sum(len(str(m.content)) for m in runtime.session_messages), 24000)
        pending = set()
        for message in runtime.session_messages:
            if isinstance(message, AIMessage):
                self.assertFalse(pending)
                pending = {call["id"] for call in message.tool_calls}
            elif isinstance(message, ToolMessage):
                self.assertIn(message.tool_call_id, pending)
                pending.remove(message.tool_call_id)
                data = json.loads(message.content)
                self.assertTrue(data["artifact"].startswith("responses/"))
        self.assertFalse(pending)
        self.assertTrue(list((self.work / "context").glob("*.json")))
        self.assertEqual(1, runtime.usage["model_calls"])

    def test_large_context_window_preserves_history_and_save_never_compacts(self):
        from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage, messages_to_dict
        runtime = self.runtime()
        db.set_setting("MAIN_CONTEXT_WINDOW_TOKENS", 1000000)
        runtime.session_messages[:] = [SystemMessage(content="scope"), HumanMessage(content="current")]
        for i in range(20):
            runtime.session_messages += [AIMessage(content="", tool_calls=[{"id": str(i), "name": "http_request", "args": {"url": self.url}}]),
                ToolMessage(content="response" * 3000, tool_call_id=str(i))]
        original = messages_to_dict(runtime.session_messages)
        runtime.before_model_call()
        runtime.before_model_call()
        self.assertEqual(original, messages_to_dict(runtime.session_messages))
        self.assertEqual(800000, runtime.checkpoint["context_usage"]["trigger_tokens"])
        self.assertNotIn("context_compactions", runtime.checkpoint)
        db.set_setting("MAIN_CONTEXT_WINDOW_TOKENS", 8192)
        runtime.save_session()
        self.assertEqual(original, messages_to_dict(self.runtime().session_messages))

    def test_context_threshold_counts_tool_arguments_and_preserves_recent_text(self):
        from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
        runtime = self.runtime()
        db.set_setting("MAIN_CONTEXT_WINDOW_TOKENS", 16000)
        runtime.session_messages[:] = [SystemMessage(content="scope"), HumanMessage(content="current"),
            AIMessage(content="", tool_calls=[{"id": "old", "name": "http_request", "args": {"body": "x" * 40000}}]),
            ToolMessage(content="old result", tool_call_id="old"),
            AIMessage(content="", tool_calls=[{"id": "recent", "name": "http_request", "args": {"url": self.url}}]),
            ToolMessage(content="recent full text" * 180, tool_call_id="recent")]
        expected = runtime.session_messages[-1].content
        runtime.before_model_call()
        self.assertEqual(1, runtime.checkpoint["context_compactions"])
        self.assertEqual(expected, runtime.session_messages[-1].content)
        self.assertLess(runtime.estimate_context_tokens(runtime.session_messages), 8000)
        runtime.before_model_call()
        self.assertEqual(1, runtime.checkpoint["context_compactions"])

    def test_resume_upgrades_only_legacy_automatic_token_defaults(self):
        import server
        old = build_contract(self.url, 10)
        old.pop("budget_policy_version")
        old.pop("token_budget_mode")
        old["budgets"]["tokens"] = 192000
        db.update_task(self.tid, max_rounds=10, current_round=1, task_contract_json=json.dumps(old), status="stopped")
        runtime = self.runtime()
        runtime.record_model_response(type("Response", (), {"usage_metadata": {"total_tokens": 194261}})())
        with patch.object(server.config, "PROJECT_ROOT", self.tmp), patch.object(server, "PROJECT_ROOT", self.tmp), patch("threading.Thread.start"):
            manager = server.MissionManager()
            resumed = manager.start(self.url, 3, resume_task_id=self.tid)
        new = json.loads(db.get_task(self.tid)["task_contract_json"])
        self.assertEqual("disabled", new["token_budget_mode"])
        self.assertIsNone(new["budgets"]["tokens"])
        self.assertEqual(194261, db.get_mission_runtime(self.tid)["usage"]["tokens"])

    def test_default_ten_units_continue_after_each_model_batch_without_hidden_limits(self):
        import server
        from langchain_core.messages import AIMessage
        contract = build_contract(self.url, 10)
        db.update_task(self.tid, max_rounds=10, task_contract_json=json.dumps(contract))
        worker = server.MissionWorker(self.tid, self.url, 10, self.project,
            str(self.tmp / "ui.log"), str(self.tmp / "core.log"), None, "", str(self.work))
        worker.engine = "continuous"
        worker.running = True
        calls = []
        def invoke(model, messages, role, **kwargs):
            self.assertFalse(any("本轮工具调用预算已耗尽" in str(m.content) for m in messages))
            calls.append(len(messages))
            call_id = str(len(calls))
            return AIMessage(content="", tool_calls=[
                {"id": "http-" + call_id, "name": "http_request", "args": {"url": self.url}},
                {"id": "schema-" + call_id, "name": "tool_schema", "args": {"tool_id": "curl"}}],
                usage_metadata={"input_tokens": 149000, "output_tokens": 1000, "total_tokens": 150000}), False
        with patch("agents._invoke_llm", side_effect=invoke), patch("agents.create_llm"), patch.dict("os.environ", {"OPENAI_API_KEY": "offline-fixture"}), patch("tool_catalog.get_profile", return_value={"status": "ready", "profile": {"description": "fixture"}}):
            with patch.object(server.config, "get_timestamped_report_paths", return_value=(str(self.tmp / "all-units.md"), str(self.tmp / "all-units.html"))):
                worker.run()
        self.assertEqual("completed", worker.status)
        self.assertEqual(120, len(calls))
        usage = db.get_mission_runtime(self.tid)["usage"]
        self.assertEqual(10, usage["test_units"])
        self.assertEqual(120, usage["preparation_calls"])
        self.assertEqual(120, usage["target_requests"])
        self.assertEqual(18000000, usage["tokens"])
        self.assertEqual(1, usage["report_runs"])
        self.assertNotIn("stop_reason", db.get_mission_runtime(self.tid)["checkpoint"])

    def test_resume_discards_old_generated_limits_but_preserves_explicit_choices(self):
        from mission_contract import inherited_budget_overrides
        old_limits = {"test_units": 10, "tool_calls": 220, "target_requests": 200, "model_calls": 170,
                      "preparation_calls": 20, "repair_calls": 3, "tokens": 1344000, "wall_seconds": 1800}
        old = {"budget_policy_version": 2, "token_budget_mode": "auto", "budgets": old_limits}
        self.assertEqual({}, inherited_budget_overrides(old))
        old["token_budget_mode"] = "explicit"
        self.assertEqual({"tokens": 1344000}, inherited_budget_overrides(old))
        unlimited = build_contract(self.url, 1, {**inherited_budget_overrides(old), "tokens": 0})
        self.assertIsNone(unlimited["budgets"]["tokens"])
        self.assertEqual([], unlimited["explicit_budget_keys"])

    def test_agent_requested_stop_remains_partial_instead_of_completed(self):
        import server
        worker = server.MissionWorker(self.tid, self.url, 1, self.project,
            str(self.tmp / "ui.log"), str(self.tmp / "core.log"), None, "", str(self.work))
        worker.engine = "continuous"
        worker.running = True
        def unit(*args, runtime, **kwargs):
            self.request(runtime)
            return {"main_decision": {"decision": "stop", "reason": "需要用户提供登录会话"}}
        with patch("continuous_agent.run_main_unit", side_effect=unit), patch.dict("os.environ", {"OPENAI_API_KEY": "offline-fixture"}):
            with patch.object(server.config, "get_timestamped_report_paths", return_value=(str(self.tmp / "stopped.md"), str(self.tmp / "stopped.html"))):
                worker.run()
        self.assertEqual("stopped", worker.status)
        self.assertEqual("agent_stop", db.get_mission_runtime(self.tid)["checkpoint"]["stop_reason"]["kind"])
        self.assertEqual(1, db.get_mission_runtime(self.tid)["usage"]["test_units"])

    def test_resume_input_passes_token_allowance_and_rejects_invalid_budget(self):
        import server
        from fastapi import HTTPException
        manager = server.MissionManager()
        with patch.object(server, "mission_manager", manager), patch.object(server.config, "PROJECT_ROOT", self.tmp), patch.object(server, "PROJECT_ROOT", self.tmp), patch("threading.Thread.start"):
            with self.assertRaises(HTTPException) as invalid:
                server.task_input(self.tid, server.TaskInputReq(content="continue", rounds=1, budgets={"tokens": -1}))
            self.assertEqual(400, invalid.exception.status_code)
            result = server.task_input(self.tid, server.TaskInputReq(content="continue", rounds=1, budgets={"tokens": 1000}))
        self.assertEqual(1000, result["task"]["effective_config"]["budgets"]["tokens"])


if __name__ == "__main__":
    unittest.main()
