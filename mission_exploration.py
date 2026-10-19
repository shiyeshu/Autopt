"""Evidence-backed exploration frontier and early completion review. No network."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import database as db
from mission_contract import in_scope, target_host
from mission_assets import LinkParser


def references(text: str, source_url: str) -> list[dict]:
    """Extract concrete HTML/JS references, including relative and lazy imports."""
    parser = LinkParser()
    try:
        parser.feed(text[:200000])
    except Exception:
        pass
    normalized = text.replace("\\/", "/")
    literals = re.findall(r'''["'`]([^"'`\s<>\\]{1,300})["'`]''', normalized)
    request_paths = set(re.findall(r'''\.(?:request|get|post|put|delete|patch)\(\s*["'`](/[^"'`\s]{1,300})["'`]''', normalized))
    result = {}
    for ref in parser.links + literals:
        if any(c in ref for c in ("${", "{", "}", "*")) or ref.startswith(("data:", "javascript:", "#")):
            continue
        if ref in request_paths:
            result[ref] = {"path": ref, "kind": "api_path", "priority": 85,
                           "requires_origin_resolution": True}
            continue
        try:
            path = urlsplit(ref).path
        except ValueError:
            continue
        script = path.lower().endswith((".js", ".mjs"))
        if not script and not ref.startswith(("/", "http://", "https://")):
            continue
        if (not path and not ref.startswith(("//", "http://", "https://"))) or re.search(r"\.(?:css|png|jpe?g|svg|gif|woff2?|ico|map|txt|xml|pdf)$", path, re.I):
            continue
        base = source_url
        if ref.startswith(("assets/", "static/")):
            parsed = urlsplit(source_url)
            base = urlunsplit((parsed.scheme, parsed.netloc, "/", "", ""))
        try:
            resolved = urljoin(base, ref)
            parts = urlsplit(resolved)
        except ValueError:
            continue
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or ("." not in parts.hostname and parts.hostname != urlsplit(source_url).hostname)
                or parts.username or parts.password):
            continue
        resolved = urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))
        business = bool(re.search(r"(?:api|rest|auth|login|user|order|pay|product|service|request|route|account|cart)", path, re.I))
        vendor = bool(re.search(r"(?:vendor|react|polyfill|scheduler|resizeobserver|lodash|tslib|style|arco|workbox|spin|animate|stencil|ion-)", path, re.I))
        source_parent = ".".join((urlsplit(source_url).hostname or "").split(".")[-2:])
        external_service = ref.startswith("//") and parts.hostname.endswith("." + source_parent)
        third_party = not (parts.hostname == urlsplit(source_url).hostname or parts.hostname.endswith("." + source_parent))
        result[resolved] = {"url": resolved, "kind": "script" if script else "service_origin" if external_service else "endpoint_or_page",
                            "priority": 10 if third_party or vendor else 95 if business and script else 90 if business or external_service else 50 if script else 60}
        if len(result) >= 1500:
            break
    return list(result.values())


def _request_identity(value: str) -> str:
    try:
        parts = urlsplit(value)
        host = target_host(value)
        authority = f'[{host}]' if ':' in host else host
        port = parts.port
        if port is not None and (parts.scheme, port) not in {('http', 80), ('https', 443)}:
            authority += f':{port}'
        return urlunsplit((parts.scheme.lower(), authority, parts.path or '/', parts.query, ''))
    except ValueError:
        return value.split('#', 1)[0]


def frontier(task_id: int, contract: dict) -> dict:
    runtime = db.get_mission_runtime(task_id)
    work = Path(runtime.get("config", {}).get("work_dir") or ".").resolve()
    events = db.all_mission_events(task_id, kinds=["test"])
    visited, candidates, unresolved, sources = set(), {}, {}, []
    seeds = contract.get('targets', [])
    for seed in seeds if len(seeds) > 1 or contract.get('scope_revision', 0) else []:
        seed = seed if '://' in seed else 'https://' + seed
        if in_scope(seed, contract):
            candidates[seed] = {'url': seed, 'kind': 'seed_target', 'priority': 110, 'source_event_id': 'user'}
    for event in events:
        payload = event["payload"]
        url = payload.get("url")
        if not url or payload.get("request_kind") != "target":
            continue
        visited.add(_request_identity(url))
        if payload.get("http_status") != 200:
            continue
        text = str(payload.get("body") or "")
        artifact = payload.get("stdout_artifact")
        if artifact:
            path = (work / artifact).resolve()
            if path.is_relative_to(work) and path.is_file() and path.stat().st_size <= 4000000:
                text = path.read_text(encoding="utf-8", errors="replace")
                text = text.replace("\r\n", "\n").partition("\n\n")[2] or text
        sources.append(event["event_id"])
        for item in references(text, url):
            if item["kind"] == "api_path":
                unresolved.setdefault(item["path"], {**item, "source_event_id": event["event_id"]})
                continue
            candidates.setdefault(item["url"], {**item, "source_event_id": event["event_id"]})
    for seed in seeds:
        if '://' not in seed and any(target_host(url) == target_host(seed) for url in visited):
            candidates.pop('https://' + seed, None)
    pending = sorted((item for url, item in candidates.items() if _request_identity(url) not in visited and in_scope(url, contract)),
                     key=lambda item: (-item["priority"], item["url"]))
    outside = sorted((item for url, item in candidates.items() if not in_scope(url, contract)),
                     key=lambda item: (-item["priority"], item["url"]))
    return {"pending_count": len(pending), "relevant_pending_count": sum(item["priority"] >= 50 for item in pending),
            "pending": pending[:30], "outside_scope_count": len(outside), "outside_scope": outside[:12],
            "unresolved_api_path_count": len(unresolved), "unresolved_api_paths": list(unresolved.values())[:12],
            "source_event_ids": sources[-12:], "visited_count": len(visited), "state": "candidates_not_vulnerabilities"}


def review_completion(runtime, decision: dict) -> dict:
    """Do not turn 'no value' into task completion while units remain."""
    if decision.get("decision") not in {"stop", "report"} or decision.get("runtime_error"):
        return decision
    unit_limit = runtime.contract["budgets"].get("test_units")
    if unit_limit is not None and runtime.usage.get("test_units", 0) >= unit_limit:
        return decision
    coverage = frontier(runtime.task_id, runtime.contract)
    runtime.checkpoint["exploration"] = coverage
    requested = decision.get("termination")
    requested = requested if isinstance(requested, dict) else {}
    refs = requested.get("evidence_ids")
    refs = [ref for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else []
    events = {event["event_id"]: event for event in db.all_mission_events(runtime.task_id, kinds=["test"])}
    cited = [events[ref]["payload"] for ref in refs if isinstance(ref, str) and ref in events]
    kind = requested.get("kind")
    justified = False
    if kind == "scope_blocked" and not coverage["relevant_pending_count"]:
        justified = any(item["priority"] >= 90 and item["source_event_id"] in refs for item in coverage["outside_scope"])
    elif kind == "needs_credentials" and not coverage["relevant_pending_count"]:
        justified = any(p.get("http_status") in {401, 403} and
            re.search(r"/(?:api|rest|account|order|user|auth)(?:/|\b)", urlsplit(p.get("url", "")).path, re.I) for p in cited)
    elif kind == "target_unavailable":
        recent = list(events.values())[-3:]
        justified = len(recent) == 3 and all(e["event_id"] in refs and not e["payload"].get("http_status") and
            e["payload"].get("status") in {"timeout", "nonzero"} for e in recent)
    if justified:
        message = "测试覆盖受限，提前停止：" + str(requested.get("reason") or decision.get("reason") or kind)
        runtime.checkpoint["stop_reason"] = {"kind": "coverage_limit", "message": message}
        db.save_runtime_checkpoint(runtime.task_id, runtime.checkpoint)
        return decision
    if unit_limit is None:
        if runtime.usage.get("target_actions", 0) and str(decision.get("reason") or "").strip():
            runtime.checkpoint["stop_reason"] = {"kind": "autonomous_complete",
                "message": "AI 自主结束：" + str(decision["reason"])}
            db.save_runtime_checkpoint(runtime.task_id, runtime.checkpoint)
            return decision
        result = {**decision, "decision": "redirect", "reason": "尚无实际目标测试证据或未说明结束依据，继续执行用户任务。",
                  "next_intent": "根据用户要求执行范围内验证，提供实际观察后再判断是否完成。"}
        runtime.commit_decision(result)
        return result
    remaining = unit_limit - runtime.usage.get("test_units", 0)
    next_steps = coverage["pending"][:6]
    reason = f"尚有 {remaining} 个测试单元，不能仅以静态托管、未发现漏洞或没有继续价值提前收尾。"
    intent = ("优先分析已发现的业务脚本、路由和接口，提出可证伪假设并进行范围内对照验证。" +
              json.dumps(next_steps, ensure_ascii=False) if next_steps else
              "复核业务入口、认证状态和已有假设的覆盖缺口；若确实受授权范围、登录态或目标不可用阻塞，提供 termination.kind 与实际证据。")
    result = {**decision, "decision": "redirect", "completion_request": {"decision": decision["decision"], "reason": decision.get("reason", "")},
              "reason": reason, "next_intent": intent}
    db.append_mission_event(runtime.task_id, "observation", actor="runtime",
        payload={"type": "completion_review", "accepted": False, "remaining_units": remaining,
                 "relevant_pending": coverage["relevant_pending_count"], "requested": result["completion_request"]}, summary=reason)
    runtime.commit_decision(result)
    return result
