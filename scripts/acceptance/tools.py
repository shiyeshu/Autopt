"""Run installed curl/httpx/nmap against a loopback fixture, never an external host."""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    output = root / "data" / "acceptance" / ("tools-" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    output.mkdir(parents=True)
    os.environ["AUTOPT_DB_PATH"] = str(output / "tools.db")
    import database as db
    import tool_catalog
    from mission_contract import build_contract
    from catalog_gateway import CatalogExecutionGateway
    from continuous_runtime import ContinuousRuntime
    from task_logging import set_task_context
    db.set_setting("TOOLS_ROOT_DIR", str(root / "aptools"))
    tool_catalog.discover()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<title>AutoPT tools fixture</title><h1>loopback</h1>")
        def log_message(self, *args):
            pass
    class Fixture(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            # Connect scans close a TCP stream without sending an HTTP request.
            pass
    fixture = Fixture(("127.0.0.1", 0), Handler)
    threading.Thread(target=fixture.serve_forever, daemon=True).start()
    target = f"http://127.0.0.1:{fixture.server_port}/"
    work = output / "workspace"
    work.mkdir()
    contract = build_contract(target, 3)
    project = db.create_project("Local installed tools acceptance")
    tid = db.create_task(project, "Local installed tools", target, 3)
    db.update_task(tid, engine="continuous", task_contract_json=json.dumps(contract))
    set_task_context(task_id=tid, work_dir=str(work))
    runtime = ContinuousRuntime(tid, CatalogExecutionGateway(tid, contract, str(work)), contract=contract, budget=contract["budgets"])
    results = []
    try:
        for name in ("http_request", "curl", "httpx", "nmap"):
            cap = tool_catalog.get_profile(name) if name != "http_request" else {"status": "ready", "profile": {"adapter": "builtin"}}
            if name == "httpx" and cap["profile"].get("execution_note"):
                try:
                    tool_catalog.build_argv(name, target)
                except ValueError:
                    results.append({"tool": name, "status": "dependency_blocked", "passed": True,
                                    "executed": False, "reason": cap["profile"]["execution_note"]})
                    continue
                raise AssertionError("httpx missing dependency was not blocked")
            if cap["status"] != "ready" or not cap["profile"].get("adapter"):
                raise AssertionError(name + " adapter is unavailable")
            options = {"ports": str(fixture.server_port), "timeout": 10} if name == "nmap" else {"timeout": 5}
            action = runtime.plan_action("Loopback tool acceptance", {"tool_id": name, "target": target, "options": options})
            result = runtime.run_tool(action["action_id"])
            passed = result.status == "success" and (any(s["port"] == fixture.server_port for s in result.metadata.get("services", [])) if name == "nmap" else result.metadata.get("http_status") == 200)
            results.append({"tool": name, "status": result.status, "http_status": result.metadata.get("http_status"),
                            "services": result.metadata.get("services", []), "passed": passed,
                            "error": result.stderr[:500] if not passed else ""})
    finally:
        fixture.shutdown(); fixture.server_close()
        set_task_context()
    summary = {"passed": all(item["passed"] for item in results), "tools": results, "usage": db.get_mission_runtime(tid)["usage"], "output": str(output)}
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
