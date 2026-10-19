"""Model tools with small schemas; every network action goes through runtime."""
from __future__ import annotations

import json
import re
from pathlib import Path

from langchain_core.tools import tool


def build_mission_tools(runtime):
    @tool
    def complete_unit(decision: str, summary: str, next_intent: str = "",
                      hypothesis_updates: list[dict] | None = None, findings: list[dict] | None = None,
                      termination: dict | None = None) -> str:
        """Finish this unit with a structured decision (continue/redirect/stop/report), observed summary and next action. Never fabricate evidence IDs."""
        from contracts import validate_main_decision
        value = validate_main_decision({"decision": decision, "reason": summary, "next_intent": next_intent,
            "hypothesis_updates": hypothesis_updates or [], "findings": findings or [],
            **({"termination": termination} if termination else {})})
        return json.dumps({"unit_decision": value}, ensure_ascii=False)
    def execute(tool_id, target, options):
        action = runtime.plan_action("target verification", {"tool_id": tool_id, "target": target,
            "options": options or {}, "request_kind": "target"})
        result = runtime.run_tool(action["action_id"])
        return json.dumps({"action_id": action["action_id"], "event_id": (result.metadata.get("event") or {}).get("event_id"),
            "status": result.status, "exit_code": result.exit_code,
            "http_status": result.metadata.get("http_status"),
            "stdout": result.stdout[:10000], "stderr": result.stderr[:1500],
            "truncated": len(result.stdout) > 10000, "artifact": (result.metadata.get("event") or {}).get("payload", {}).get("stdout_artifact")}, ensure_ascii=False)

    @tool
    def http_request(url: str, method: str = "GET", headers: dict | None = None,
                     body: str | None = None, timeout: int = 10) -> str:
        """Request one in-scope HTTP URL. Redirects are returned, never auto-followed. Evidence is saved automatically."""
        return execute("http_request", url, {"method": method, "headers": headers or {}, "body": body, "timeout": timeout})

    @tool
    def run_catalog_tool(tool_id: str, target: str, options: dict | None = None) -> str:
        """Run a ready local catalog adapter using typed options. Read tool_schema first; never guess CLI flags."""
        return execute(tool_id, target, options)

    @tool
    def tool_schema(tool_id: str) -> str:
        """Get installed version and supported semantic options for one catalog tool."""
        runtime.reserve("preparation_calls")
        from tool_catalog import get_profile
        cap = get_profile(tool_id)
        p = {key: value for key, value in cap["profile"].items()
             if key in {"description", "entrypoint", "version", "adapter", "arguments_schema", "execution_note"}}
        return json.dumps({"tool_id": tool_id, "status": cap["status"], "profile": p}, ensure_ascii=False)

    @tool
    def knowledge_search(query: str, limit: int = 5, category: str = "") -> str:
        """Search AutoPT's local knowledge base for prior experience and testing notes. Results are references, never target evidence."""
        query = str(query or "").strip()
        category = str(category or "").strip()
        if not query or len(query) > 500:
            raise ValueError("query must contain 1..500 characters")
        if not 1 <= int(limit) <= 10:
            raise ValueError("limit must be between 1 and 10")
        if len(category) > 60:
            raise ValueError("category is too long")
        runtime.reserve("preparation_calls")
        from rag_store import rag_store
        entries = rag_store.search(query, limit=int(limit), category=category or None)
        results = [{
            "title": str(entry.get("title", ""))[:300],
            "category": str(entry.get("category", ""))[:60],
            "content": str(entry.get("content", ""))[:1600],
            "source_task_id": entry.get("source_task_id"),
            "source_task_title": str(entry.get("source_task_title") or "")[:300],
        } for entry in entries]
        return json.dumps({
            "query": query,
            "count": len(results),
            "results": results,
            "state": "reference_knowledge_not_target_evidence",
            "notice": "知识库内容只作参考，仍须通过本次任务的工具结果和证据验证。",
        }, ensure_ascii=False)

    @tool
    def read_artifact(path: str, offset: int = 0, limit: int = 10000) -> str:
        """Read a saved response artifact inside this task workspace. Does not consume target test units."""
        runtime.reserve("preparation_calls")
        root = Path(runtime.gateway.work_dir).resolve()
        location = (root / path).resolve()
        if not location.is_relative_to(root) or not location.is_file():
            raise ValueError("artifact outside task workspace or missing")
        if offset < 0 or not 1 <= limit <= 20000:
            raise ValueError("invalid offset/limit")
        with location.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            return handle.read(limit)

    @tool
    def analyze_artifact(path: str, mode: str = "text", query: str = "") -> str:
        """Analyze a whole saved response locally without scripts. Modes: text literal search, html links/forms, javascript route candidates, json keys. Results are observations, not verified vulnerabilities."""
        runtime.reserve("preparation_calls")
        root = Path(runtime.gateway.work_dir).resolve()
        location = (root / path).resolve()
        if not location.is_relative_to(root) or not location.is_file() or location.stat().st_size > 4_000_000:
            raise ValueError("artifact outside task workspace, missing or too large")
        text = location.read_text(encoding="utf-8", errors="replace")
        if mode == "html":
            from html.parser import HTMLParser
            class Parser(HTMLParser):
                def __init__(self):
                    super().__init__(); self.items = []
                def handle_starttag(self, tag, attrs):
                    if tag in {"a", "script", "form", "input", "iframe"} and len(self.items) < 100:
                        self.items.append({"tag": tag, "attributes": dict(attrs)})
            parser = Parser(); parser.feed(text)
            data = {"elements": parser.items, "state": "observed_markup_not_verified_business_flow"}
        elif mode == "javascript":
            from mission_exploration import references
            import database as db
            source_url = next((e["payload"].get("url", "") for e in db.all_mission_events(runtime.task_id, kinds=["test"])
                               if e["payload"].get("stdout_artifact") and
                               (root / e["payload"]["stdout_artifact"]).resolve() == location), runtime.contract.get("target", ""))
            candidates = sorted(references(text, source_url), key=lambda item: (-item["priority"], item.get("url", item.get("path", ""))))
            data = {"references": candidates[:100], "reference_count": len(candidates),
                    "route_candidates": [item["url"] for item in candidates if item["kind"] == "endpoint_or_page"][:100],
                    "state": "inferred_not_requested"}
        elif mode == "json":
            body = text.replace("\r\n", "\n").partition("\n\n")[2] if text.startswith("HTTP") else text
            value = json.loads(body)
            data = {"type": type(value).__name__, "keys": list(value)[:100] if isinstance(value, dict) else [],
                    "length": len(value) if isinstance(value, (list, dict)) else None}
        else:
            if not query or len(query) > 200:
                raise ValueError("text mode requires a literal query of 1..200 characters")
            matches, start = [], 0
            while len(matches) < 40:
                offset = text.find(query, start)
                if offset < 0:
                    break
                matches.append({"offset": offset, "context": text[max(0, offset - 120):offset + len(query) + 180]})
                start = offset + len(query)
            data = {"matches": matches, "source_characters": len(text)}
        encoded = json.dumps(data, ensure_ascii=False)
        while len(encoded) > 20000:
            lists = [value for value in data.values() if isinstance(value, list) and value]
            if not lists:
                break
            longest = max(lists, key=len)
            del longest[max(0, len(longest) // 2):]
            data["truncated"] = True
            encoded = json.dumps(data, ensure_ascii=False)
        return encoded

    return [http_request, run_catalog_tool, tool_schema, knowledge_search, read_artifact,
            analyze_artifact, complete_unit]
