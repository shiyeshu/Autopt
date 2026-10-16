"""Regression of task 65: tool budget exhaustion, script handoff and false completion."""
import json
import tempfile
import threading
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import database
import task_logging


class ProbePipelineTests(unittest.TestCase):
    def test_real_nonzero_process_reports_exit_code_and_stderr_with_long_stdout(self):
        from tools.custom_tools import execution_tool
        import sys
        with tempfile.TemporaryDirectory(prefix="autopt-exit-") as tmp:
            task_logging.set_task_context(work_dir=tmp, core_path=str(Path(tmp) / "core.log"))
            try:
                path = Path(tmp) / "failure.py"
                path.write_text(
                    "import sys\nprint('x'*6000)\nsys.stderr.write('probe error detail')\nsys.exit(7)\n",
                    encoding="utf-8")
                output = execution_tool.invoke({"cmd": f'"{sys.executable}" "{path}"'})
                self.assertIn("执行失败", output)
                self.assertIn("exit_code=7", output)
                self.assertIn("probe error detail", output)
                self.assertLess(len(output), 8000)
            finally:
                task_logging.set_task_context()

    def test_worker_continues_after_negated_marker_and_archives_completion_round(self):
        import server
        with tempfile.TemporaryDirectory(prefix="autopt-worker-") as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(database, "DB_PATH", Path(tmp) / "test.db"))
            database.init_db()
            tid = database.create_task(None, "worker regression", "fixture://local")
            worker = server.MissionWorker(tid, "fixture://local", 10, None,
                str(Path(tmp) / "ui.log"), str(Path(tmp) / "core.log"), None, "", tmp)
            rounds = []
            def invoke(state):
                rounds.append(state["current_round"])
                return {**state, "strategy": (
                    "（任务尚未达成完成标准，不输出 TASK_DONE）" if len(rounds) == 1 else "Verified\nTASK_DONE"
                ), "execution_result": "fixture response", "progress_summary": "observed"}
            stack.enter_context(patch.object(server, "create_assault_graph", return_value=SimpleNamespace(invoke=invoke)))
            stack.enter_context(patch.object(server, "create_reporting_graph"))
            stack.enter_context(patch.object(server, "_get_compress_config", return_value={"enabled": False}))
            stack.enter_context(patch.object(server, "_extract_assets_from_tool_results"))
            stack.enter_context(patch.object(worker, "_notify"))
            stack.enter_context(patch.object(worker, "_finalize_report"))
            stack.enter_context(patch.dict(__import__("os").environ, {"OPENAI_API_KEY": "offline-test"}))
            stack.callback(task_logging.set_task_context)
            worker.run()
            self.assertEqual("", worker.last_error)
            self.assertEqual([1, 2], rounds)
            self.assertEqual(2, database.get_task(tid)["current_round"])

    def test_completion_marker_must_be_an_explicit_final_line(self):
        for text in (
            "（任务未达成完成标准，不输出 TASK_DONE）",
            "Do not output TASK_DONE",
            "TASK_DONE\nStill working",
            "`TASK_DONE`",
            "",
        ):
            with self.subTest(text=text):
                self.assertFalse(task_logging.has_completion_decision(text))
        self.assertTrue(task_logging.has_completion_decision("Verified complete\nTASK_DONE\n"))

    def test_script_handoff_and_real_http_request_after_tool_budget_exhaustion(self):
        import agents
        from agent_manager import agent_manager
        from langchain_core.messages import AIMessage
        from security import PathSandbox
        from tool_cache import tool_cache
        import tools.system_tools as system_tools

        requests = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"autopt-live-ok")

            def log_message(self, *args):
                pass

        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        with tempfile.TemporaryDirectory(prefix="autopt-real-probe-") as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(database, "DB_PATH", Path(tmp) / "test.db"))
            database.init_db()
            tid = database.create_task(None, "probe regression", "http://127.0.0.1")
            task_logging.set_task_context(task_id=tid, work_dir=tmp, stop_event=threading.Event(),
                                         core_path=str(Path(tmp) / "core.log"), ui_path=str(Path(tmp) / "ui.log"))
            stack.callback(task_logging.set_task_context)
            stack.callback(task_logging.take_tool_results, tid)
            stack.enter_context(patch.object(system_tools, "PROJECT_SANDBOX", PathSandbox(tmp)))
            for name in ("write_ui_log", "write_core_log"):
                stack.enter_context(patch.object(agents, name))
            stack.enter_context(patch.object(agents, "build_context_injections", return_value=""))
            stack.enter_context(patch.object(agent_manager, "get_tools_for", return_value=[]))
            for name in ("increment_usage", "record_call", "build_tool_hint"):
                stack.enter_context(patch.object(tool_cache, name, return_value=""))
            stack.enter_context(patch.object(agents, "mission_control", SimpleNamespace(stopped=False)))
            path = Path(tmp) / "recon_round1.py"  # Original failure used a non-engine_script name.
            source = (
                "import urllib.request\n"
                f"with urllib.request.urlopen('http://127.0.0.1:{http.server_port}/health', timeout=5) as r:\n"
                "    print(str(r.status) + ' ' + r.read().decode())\n"
            )
            bound = object()
            model = SimpleNamespace(bind_tools=lambda tools: bound)
            stack.enter_context(patch.object(agents, "create_llm", return_value=model))
            calls = [
                ("file_write_tool", {"filename": str(path), "content": source}),
                ("file_read_tool", {"filename": str(path)}),
                ("execution_tool", {"cmd": f'"{__import__("sys").executable}" -m py_compile "{path}"'}),
                ("execution_tool", {"cmd": "echo SCRIPT_READY"}),
            ]
            seen_models = []
            def invoke(llm, messages, role):
                seen_models.append(llm)
                index = len(seen_models) - 1
                if index < len(calls):
                    name, args = calls[index]
                    return AIMessage(content="", tool_calls=[{"id": str(index), "name": name, "args": args}]), False
                # This is the reserved final call; no bound execution tools.
                self.assertIs(llm, model)
                return AIMessage(content=json.dumps({"file_path": str(path)})), False
            stack.enter_context(patch.object(agents, "_invoke_llm", side_effect=invoke))
            state = {"operator_command": '{"action":"script","request":"probe local health"}',
                     "script_request": "probe local health"}
            scripted = agents.script_engine_node(state)
            handoff = json.loads(scripted["script_engine_result"])
            self.assertEqual(str(path), handoff["file_path"])
            self.assertEqual(5, len(seen_models))
            self.assertEqual([], requests)  # Preparation must not execute the target script.
            result = agents.executor_node(scripted)
            self.assertIn("200 autopt-live-ok", result["execution_result"])
            self.assertEqual(["/health"], requests)
            events = database.list_mission_events(tid)
            probes = [e for e in events if e["kind"] == "test" and e["summary"].startswith("200")]
            self.assertEqual(1, len(probes))
            self.assertEqual("success", probes[0]["payload"]["status"])

    def test_script_recovery_uses_current_successful_write_not_old_filename(self):
        import agents
        with tempfile.TemporaryDirectory(prefix="autopt-handoff-") as tmp, patch.object(
                database, "DB_PATH", Path(tmp) / "test.db"):
            database.init_db()
            tid = database.create_task(None, "handoff regression", "fixture://local")
            task_logging.set_task_context(task_id=tid, work_dir=tmp)
            self.addCleanup(task_logging.set_task_context)
            self.addCleanup(task_logging.take_tool_results, tid)
            path = Path(tmp) / "recon_round1.py"
            path.write_text("print('ready')", encoding="utf-8")
            def loop(*args, **kwargs):
                task_logging.append_tool_result("file_write_tool", {"filename": str(path)}, "✅ 内容写入成功！")
                return "SYSTEM ERROR: final response unavailable"
            with patch.object(agents, "execute_agent_logic", side_effect=loop), patch.object(agents, "write_ui_log"), patch.object(agents, "write_core_log"):
                result = agents.script_engine_node({"script_request": "local probe"})
                self.assertEqual(str(path.resolve()), json.loads(result["script_engine_result"])["file_path"])
                # A previous call's file is not a valid recovery candidate.
                with patch.object(agents, "execute_agent_logic", return_value="no result"):
                    second = agents.script_engine_node({"script_request": "different probe"})
                self.assertIn("error", json.loads(second["script_engine_result"]))
                def failed(*args, **kwargs):
                    loop()
                    return '{"error":"syntax check failed"}'
                with patch.object(agents, "execute_agent_logic", side_effect=failed):
                    failed_result = agents.script_engine_node({"script_request": "invalid script"})
                self.assertEqual("syntax check failed", json.loads(failed_result["script_engine_result"])["error"])


if __name__ == "__main__":
    unittest.main()
