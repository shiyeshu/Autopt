"""Exercise the production MAIN with the configured model against a local fixture.

No external target is scanned. Credentials are read from local settings without
printing them; tasks, artifacts and summaries use data/acceptance/.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    output = root / "data" / "acceptance" / datetime.now().strftime("%Y%m%d_%H%M%S")
    output.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{root / 'data' / 'autopt.db'}?mode=ro", uri=True)
    settings = {key: json.loads(value) for key, value in source.execute("SELECT key,value FROM settings")}
    source.close()
    os.environ["AUTOPT_DB_PATH"] = str(output / "acceptance.db")
    os.environ["AUTOPT_REPORTS_DIR"] = str(output / "reports")
    os.environ["AUTOPT_INITIAL_ADMIN_PASSWORD"] = "isolated-acceptance-not-a-login"
    import database as db
    for key, value in settings.items():
        if key.startswith(("OPENAI_", "MAIN_", "SHADOW_")) or key == "TOOLS_ROOT_DIR":
            db.set_setting(key, value)
    import server
    from mission_contract import build_contract
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            status, mime = 200, "text/html; charset=utf-8"
            body = ('<html><title>AutoPT local acceptance</title><body>'
                    '<script type="module" src="/assets/index.js"></script>'
                    '<a href="/merchant/register">商户注册</a></body></html>')
            if self.path == "/assets/index.js":
                mime = "text/javascript"
                body = '/*' + 'bundled vendor filler ' * 1800 + '*/\nimport("./OrderService.js");'
            elif self.path == "/assets/OrderService.js":
                mime = "text/javascript"
                body = ('const API_BASE = window.location.origin; '
                        'export const getOrders = () => fetch(API_BASE + "/api/orders", {credentials:"include"});')
            elif self.path == "/api/orders":
                status, mime, body = 401, "application/json", '{"error":"authentication required"}'
            elif self.path == "/merchant/register":
                body = ('<form action="/merchant/register"><input name="phone">'
                        '<input name="sms_code" required>短信验证码必填</form>')
            elif self.path != "/":
                status, body = 404, "Not found"
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.end_headers()
            self.wfile.write(body.encode())
        def log_message(self, *args):
            pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    target = f"http://127.0.0.1:{http.server_port}/"
    project = db.create_project("Local release acceptance")
    tid = db.create_task(project, "真实模型本地 SPA 业务探索验收", target, 3)
    contract = build_contract(target, 3)
    db.update_task(tid, engine="continuous", task_contract_json=json.dumps(contract))
    db.append_task_requirement(tid, "仅测试此本地fixture（只读，不提交注册）。沿前端脚本和懒加载业务模块定位实际订单接口，确认未登录访问结果；检查注册页面的短信验证步骤。不要把静态SPA视为没有动态业务，不要猜测路径扫描。缺少安全响应头和公开注册入口不能认定漏洞。不要扫描其它端口/主机，不要生成报告文件，由系统生成报告。")
    work = output / "workspace"
    work.mkdir()
    worker = server.MissionWorker(tid, target, 3, project, str(output / "ui.log"),
                                  str(output / "mission.log"), None, "", str(work))
    worker.engine = "continuous"
    worker.running = True
    started = time.monotonic()
    original = server.config.get_timestamped_report_paths
    server.config.get_timestamped_report_paths = lambda value: (str(output / "report.md"), str(output / "report.html"))
    try:
        worker.run()
    finally:
        server.config.get_timestamped_report_paths = original
        http.shutdown(); http.server_close()
    usage = db.get_mission_runtime(tid).get("usage", {})
    report_json = Path(worker.current_report.get("md", "")).with_suffix(".json")
    snapshot = json.loads(report_json.read_text(encoding="utf-8")) if report_json.is_file() else {}
    result = {"status": worker.status, "error": worker.last_error,
        "engine": worker.engine, "duration_seconds": round(time.monotonic() - started, 2),
        "requests": calls, "usage": usage, "confirmed_findings": len(snapshot.get("confirmed_findings", [])),
        "report": worker.current_report, "output": str(output)}
    result["passed"] = bool(worker.status in {"completed", "stopped"} and usage.get("report_runs") == 1
                            and "/assets/OrderService.js" in calls and "/api/orders" in calls
                            and "/merchant/register" in calls and not snapshot.get("confirmed_findings") and report_json.is_file())
    (output / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
