"""One evidence snapshot -> JSON, Markdown and escaped HTML. No target tools."""
from __future__ import annotations

import html
import json
from pathlib import Path

import database as db
from report_template import REPORT_CSS


REPORT_DETAILS_CSS = """
.mission-report { padding: 28px 36px; overflow-wrap: anywhere; }
.request-group { margin: 12px 0; border: 1px solid var(--border); border-radius: 8px; }
.request-group summary { cursor: pointer; padding: 12px 16px; background: #f8fafc; font-weight: 600; }
.request-table { overflow-x: auto; padding: 8px 12px; }
.request-table table { width: 100%; border-collapse: collapse; table-layout: fixed; }
.request-table th, .request-table td { padding: 8px; text-align: left; border-bottom: 1px solid #e2e8f0; vertical-align: top; }
.request-table td:nth-child(2) { overflow-wrap: anywhere; word-break: break-word; }
.request-table table:has(th:nth-child(3)) th:first-child, .request-table table:has(th:nth-child(3)) td:first-child { width: 64px; white-space: nowrap; }
.request-table table:not(:has(th:nth-child(3))) th:first-child, .request-table table:not(:has(th:nth-child(3))) td:first-child { width: 70%; }
.request-table th:nth-child(3), .request-table td:nth-child(3) { width: 44px; }
@media (max-width: 600px) { .mission-report { padding: 18px; } }
"""


def generate_report(task_id: int, md_path: str, html_path: str, presentation: dict | None = None) -> dict:
    task = db.get_task(task_id)
    if not task:
        raise ValueError("task not found")
    findings = db.list_findings(task_id)
    from finding_policy import evaluate
    validated = []
    for finding in findings:
        status, severity, verification = evaluate(task_id, finding["title"], finding["status"],
            finding["severity"], finding["evidence_ids"], finding["verification"])
        validated.append({**finding, "status": status, "severity": severity, "verification": verification})
    confirmed = [f for f in validated if f["status"] == "confirmed"]
    observations = [f for f in validated if f["status"] in {"informational", "uncertain"}]
    runtime = db.get_mission_runtime(task_id) or {}
    usage = runtime.get("usage") or {}
    events = db.all_mission_events(task_id)
    target_events = [e for e in events if e["kind"] == "test" and e["payload"].get("request_kind") == "target"]
    diagnostics = [e for e in events if e["kind"] == "diagnostic" or
        (e["kind"] == "test" and e["payload"].get("status") not in {"success", None})]
    limits = []
    termination = runtime.get("checkpoint", {}).get("stop_reason")
    if termination:
        limits.append(termination.get("message", "任务提前停止，测试覆盖不完整。"))
    if not target_events:
        limits.append("未获得目标侧测试证据，不能判断目标是否存在漏洞。")
    if not confirmed:
        limits.append("本次测试未确认漏洞；此结论不等于目标没有漏洞。")
    limits = list(dict.fromkeys(limits))
    if usage.get("network_tool_actions"):
        limits.append(f"第三方网络工具共执行 {usage['network_tool_actions']} 次；其内部网络请求未计入精确 HTTP 请求数。")
    contract = json.loads(task.get('task_contract_json') or '{}')
    snapshot = {"task_id": task_id, "target": task["target"], "targets": contract.get('targets', [task['target']]), "engine": task.get("engine", "legacy"),
                "test_units": int(task.get("current_round") or 0), "usage": usage,
                "termination": termination, "budget_limits": runtime.get("config", {}).get("budget", {}),
                "confirmed_findings": confirmed, "observations": observations,
                "coverage_limitations": limits, "target_event_ids": [e["event_id"] for e in target_events],
                "diagnostic_count": len(diagnostics)}
    assets = [a for a in db.list_assets(task["project_id"]) if a.get("task_id") == task_id] if task.get("project_id") else []
    snapshot["assets"] = [{"type": a["asset_type"], "value": a["value"], "source": a["source"]} for a in assets]
    groups = {}
    for event in target_events:
        payload = event["payload"]
        url = str(payload.get("url") or (payload.get("invocation") or {}).get("target") or "未记录地址")
        method = str(payload.get("method") or ((payload.get("invocation") or {}).get("options") or {}).get("method") or "GET")
        status = payload.get("http_status")
        label = f"HTTP {status}" if isinstance(status, int) and 100 <= status <= 599 else "未获得 HTTP 状态码"
        group = groups.setdefault(label, {"status": status, "request_count": 0, "entries": {}})
        group["request_count"] += 1
        row = group["entries"].setdefault((method, url), {"method": method, "url": url, "count": 0, "event_ids": []})
        row["count"] += 1
        row["event_ids"].append(event["event_id"])
    ordered = sorted(groups.items(), key=lambda item: (item[1]["status"] if isinstance(item[1]["status"], int) else 1000))
    snapshot["http_groups"] = [{"label": label, "status": group["status"], "request_count": group["request_count"],
                                "entries": list(group["entries"].values())} for label, group in ordered]
    display_target = snapshot['targets'][0] if len(snapshot['targets']) == 1 else f"{len(snapshot['targets'])} 个任务目标"
    lines = ["# 安全测试报告", "", "## 任务信息", "", f"- 目标：{display_target}",
             f"- 引擎：{snapshot['engine']}", f"- 测试单元：{snapshot['test_units']} / {task.get('max_rounds') or '不限制（AI 自主结束）'}",
             f"- 已确认漏洞：{len(confirmed)}", f"- 目标请求：{usage.get('target_requests', '未计量')}",
             ""]
    trusted_blocks = {}
    def fold(summary, headings, rows):
        cells = lambda values, tag: "".join(f"<{tag}>" + html.escape(str(value)) + f"</{tag}>" for value in values)
        markup = ('<details class="request-group"><summary>' + html.escape(summary) +
                  '</summary><div class="request-table"><table><thead><tr>' + cells(headings, "th") +
                  '</tr></thead><tbody>' + "".join("<tr>" + cells(row, "td") + "</tr>" for row in rows) +
                  '</tbody></table></div></details>')
        trusted_blocks[len(lines)] = markup
        lines.extend([markup, ""])
    if len(snapshot['targets']) > 1:
        fold(f"任务目标 · {len(snapshot['targets'])} 项", ('目标',), [(value,) for value in snapshot['targets']])
    lines += ["", "## 已确认漏洞", ""]
    if not confirmed:
        lines.append("本次没有已确认漏洞。")
    def describe(f):
        proof = f["verification"]
        title = ("待验证主张：" if f["status"] == "uncertain" else "") + f["title"]
        return [f"### {title}", "", f"- 状态：{f['status']}；等级：{f['severity']}",
                f"- 依据：{proof.get('reason', '尚未验证')}",
                f"- 影响：{proof.get('impact', '以关联的实测证据为准')}", ""]
    for finding in confirmed:
        lines.extend(describe(finding))
        refs = set(finding["evidence_ids"])
        for label, group in ordered:
            rows = [row for row in group["entries"].values() if refs.intersection(row["event_ids"])]
            if rows:
                fold(f"{label} · 相关漏洞证据 · {len(rows)} 项", ("方法", "地址", "次数"),
                     [(row["method"], row["url"], len(refs.intersection(row["event_ids"]))) for row in rows])
    lines += ["", "## 测试覆盖与限制", ""] + [f"- {s}" for s in limits]
    if presentation:
        lines += ["## 报告用途", "", str(presentation.get("scene", "通用")), "", "## 用户补充说明", "", str(presentation.get("notes", "无")), ""]
    text = "\n".join(lines)
    # Render from the very same Markdown source, escaping all target text.
    fragments = []
    for index, line in enumerate(lines):
        if index in trusted_blocks:
            fragments.append(trusted_blocks[index])
            continue
        escaped = html.escape(line)
        if line.startswith("### "):
            fragments.append("<h3>" + html.escape(line[4:]) + "</h3>")
        elif line.startswith("## "):
            fragments.append("<h2>" + html.escape(line[3:]) + "</h2>")
        elif line.startswith("# "):
            fragments.append("<h1>" + html.escape(line[2:]) + "</h1>")
        elif line:
            fragments.append("<p>" + escaped + "</p>")
    markup = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>安全测试报告</title>'
              '<style>' + REPORT_CSS + REPORT_DETAILS_CSS + '</style><body><div class="container"><main class="mission-report">' +
              "\n".join(fragments) + '</main></div></body></html>')
    for path, content in ((Path(md_path), text), (Path(html_path), markup),
                          (Path(md_path).with_suffix(".json"), json.dumps(snapshot, ensure_ascii=False, indent=2))):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
    return snapshot
