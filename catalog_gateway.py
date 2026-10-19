"""Production gateway for scoped HTTP and catalog-resolved argv calls."""
from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path

from execution_gateway import ExecutionGateway, ToolRunResult
from mission_contract import in_scope


class CatalogExecutionGateway(ExecutionGateway):
    def __init__(self, task_id: int, contract: dict, work_dir: str, stop_event=None):
        self.task_id = int(task_id)
        self.contract = contract
        self.work_dir = str(Path(work_dir).resolve())
        self.stop_event = stop_event

    def run(self, invocation: dict) -> ToolRunResult:
        from task_logging import record_execution_result, take_execution_result
        target = str(invocation.get("target") or invocation.get("url") or "")
        if not in_scope(target, self.contract):
            return ToolRunResult("blocked", None, stderr="目标超出任务 scope")
        tool_id = invocation.get("tool_id") or invocation.get("tool")
        if self.stop_event is not None and self.stop_event.is_set():
            return ToolRunResult("cancelled", None, cancelled=True)
        if tool_id == "http_request":
            result = self.http_request(invocation)
        else:
            from tool_catalog import build_argv
            from process_runner import run_argv
            try:
                if tool_id not in {"curl", "httpx", "nmap"} and not self.contract.get("allow_unmetered_tools"):
                    raise ValueError("当前任务未启用未计量的批量工具；请在高级预算中显式开启，或使用 HTTP 通道")
                cap, argv, timeout = build_argv(str(tool_id), target, invocation.get("options"))
                result = run_argv(argv, self.work_dir, timeout=timeout + 2, stop_event=self.stop_event)
                result = replace(result, metadata={"capability_ref": f"{cap['tool_id']}@{cap['fingerprint']}",
                    "authenticated": any(str(k).lower() in {"cookie", "authorization"} for k in (invocation.get("options") or {}).get("headers", {})) if tool_id == "curl" else None,
                    "target_requests": 1 if tool_id in {"curl", "httpx"} and result.status != "spawn_error" else 0,
                    "request_measurement": "single_request" if tool_id in {"curl", "httpx"} else "network_tool_action"})
                result = self.parse_tool_result(str(tool_id), result)
            except (ValueError, OSError) as exc:
                result = ToolRunResult("unsupported", None, stderr=str(exc), request_kind="adaptation",
                                       metadata={"target_requests": 0, "dispatched": False})
        metadata = {**result.metadata, "url": target, "request_kind": result.request_kind}
        event = record_execution_result(str(tool_id), result.status, result.exit_code,
            result.stdout, result.stderr, result.duration, task_id=self.task_id,
            tool_id=str(tool_id), timed_out=result.timed_out, cancelled=result.cancelled,
            request_kind=result.request_kind, metadata=metadata)
        take_execution_result()
        return replace(result, metadata={**metadata, "event": event})

    @staticmethod
    def parse_tool_result(tool_id: str, result: ToolRunResult) -> ToolRunResult:
        import re
        metadata = dict(result.metadata)
        if tool_id == "curl":
            matches = list(re.finditer(r"(?m)^HTTP/\S+\s+(\d{3})[^\r\n]*\r?\n", result.stdout))
            if matches:
                tail = result.stdout[matches[-1].end():]
                head, _, body = tail.replace("\r\n", "\n").partition("\n\n")
                headers = dict(line.split(":", 1) for line in head.splitlines() if ":" in line)
                metadata.update({"http_status": int(matches[-1].group(1)), "response_headers": headers, "body": body[:2000]})
        elif tool_id == "httpx":
            try:
                row = json.loads(next(line for line in result.stdout.splitlines() if line.startswith("{")))
                metadata.update({"http_status": row.get("status_code"), "technology": row.get("tech", []),
                    "title": row.get("title", ""), "response_headers": {"server": row.get("webserver", "")}})
            except (ValueError, StopIteration):
                pass
        elif tool_id == "nmap" and "<!ENTITY" not in result.stdout.upper():
            try:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(re.sub(r"<!DOCTYPE[^>]*>", "", result.stdout, flags=re.IGNORECASE))
                metadata["services"] = [{"host": host.find("address").get("addr"), "port": int(port.get("portid")),
                    "protocol": port.get("protocol"), "service": port.find("service").get("name") if port.find("service") is not None else ""}
                    for host in root.findall("host") if host.find("address") is not None
                    for port in host.findall("ports/port") if port.find("state") is not None and port.find("state").get("state") == "open"]
            except (ValueError, ET.ParseError):
                pass
        return replace(result, metadata=metadata)

    def http_request(self, invocation: dict) -> ToolRunResult:
        started = time.monotonic()
        target = str(invocation.get("target") or invocation.get("url"))
        options = dict(invocation.get("options") or {})
        try:
            method = str(options.get("method", "GET")).upper()
            if method not in {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"}:
                raise ValueError("unsupported HTTP method")
            headers = dict(options.get("headers") or {})
            if any(str(key).lower() in {"host", "proxy-authorization"} for key in headers):
                raise ValueError("host/proxy headers cannot override task scope")
            if any(any(c in str(k) + str(v) for c in "\r\n\x00") for k, v in headers.items()):
                raise ValueError("invalid HTTP headers")
            headers.setdefault("User-Agent", "AutoPT/2.1")
            body = options.get("body")
            if body is not None:
                if not isinstance(body, str) or len(body) > 100000:
                    raise ValueError("body must be a string of at most 100000 characters")
            timeout = max(1, min(int(options.get("timeout", 10)), 30))
            import sys
            from process_runner import run_argv
            request_data = {"url": target, "options": {"method": method, "headers": headers, "body": body, "timeout": timeout}}
            transport = Path(__file__).resolve().parent / "http_transport.py"
            response = run_argv([sys.executable, "-X", "utf8", str(transport)], self.work_dir,
                timeout=timeout + 1, stop_event=self.stop_event, output_limit=16_000_000,
                input_text=json.dumps(request_data, ensure_ascii=False))
            if response.status != "success":
                return replace(response, metadata={"target_requests": 0 if response.status in {"spawn_error", "cancelled"} else 1,
                    "dispatched": response.status != "spawn_error"})
            data = json.loads(response.stdout)
            text, status, response_headers = data["body"], data["http_status"], data["response_headers"]
            output = f"HTTP {status}\n" + "\n".join(f"{k}: {v}" for k, v in response_headers.items()) + "\n\n" + text
            return ToolRunResult("success", 0, output, duration=time.monotonic() - started,
                metadata={"http_status": status, "response_headers": response_headers,
                          "authenticated": any(str(k).lower() in {"cookie", "authorization"} for k in headers),
                          "method": method, "target_requests": 1, "body": text[:2000],
                          "truncated": data["truncated"], "request_measurement": "exact", "dispatched": True})
        except (ValueError, TypeError) as exc:
            return ToolRunResult("unsupported", None, stderr=str(exc), request_kind="adaptation",
                                 metadata={"target_requests": 0, "dispatched": False})
        except Exception as exc:
            import socket
            timed_out = isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout))
            return ToolRunResult("timeout" if timed_out else "nonzero", None, stderr=str(exc)[:500],
                duration=time.monotonic() - started, timed_out=timed_out,
                metadata={"target_requests": 1, "dispatched": True})
